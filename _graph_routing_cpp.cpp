#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <mutex>
#include <new>
#include <queue>
#include <unordered_map>
#include <utility>
#include <vector>

namespace {

constexpr uint8_t FLAG_BLOCKED = 0x01;
constexpr uint8_t FLAG_OCCUPIED = 0x02;
constexpr uint8_t FLAG_CROSSED = 0x04;
constexpr uint8_t FLAG_EDGE_RIGHT = 0x08;
constexpr uint8_t FLAG_EDGE_DOWN = 0x10;
constexpr uint8_t AXIS_NONE = 0xFF;

constexpr int32_t DX[4] = {1, 0, -1, 0};
constexpr int32_t DY[4] = {0, 1, 0, -1};
constexpr int32_t STEP_COST = 1;
constexpr int32_t BEND_COST = 2;
constexpr int32_t CROSSING_COST = 36;
constexpr int32_t STRICT_DETOUR_BUDGET = 96;

// Persistent tile dimensions: 32x32 = 1024 cells per tile.
constexpr int32_t PTILE_SHIFT = 5;
constexpr int32_t PTILE_SIZE = 1 << PTILE_SHIFT;
constexpr int32_t PTILE_MASK = PTILE_SIZE - 1;
constexpr size_t PTILE_CELLS = static_cast<size_t>(PTILE_SIZE) * static_cast<size_t>(PTILE_SIZE);

// Per-spoke A* search tile dimensions: 16x16 = 256 cells (1024 directed states) per tile.
constexpr int32_t STILE_SHIFT = 4;
constexpr int32_t STILE_SIZE = 1 << STILE_SHIFT;
constexpr int32_t STILE_MASK = STILE_SIZE - 1;
constexpr size_t STILE_CELLS = static_cast<size_t>(STILE_SIZE) * static_cast<size_t>(STILE_SIZE);
constexpr size_t STILE_STATES = STILE_CELLS * 4;

// Flat coarse directory ceiling (4M int32 entries = 16 MB covers >4 billion cells
// for persistent tiles and >1 billion cells for search tiles). Larger grids fall
// back seamlessly to an unordered_map without ever rejecting the routing request.
constexpr int64_t MAX_FLAT_COARSE_SLOTS = 4000000;

constexpr uint32_t START_STATE_ID = std::numeric_limits<uint32_t>::max();

struct Cell {
    int32_t x;
    int32_t y;
};

inline bool cell_less(Cell a, Cell b) noexcept {
    return (a.x != b.x) ? (a.x < b.x) : (a.y < b.y);
}

inline bool cell_eq(Cell a, Cell b) noexcept {
    return a.x == b.x && a.y == b.y;
}

struct Rect {
    int32_t x0;
    int32_t y0;
    int32_t x1;
    int32_t y1;
};

struct Bridge {
    int32_t x;
    int32_t y;
    uint8_t orientation;  // 1 = horizontal, 2 = vertical
};

struct SpokeTask {
    Cell start;
    int8_t initial_dir = -1;
    int32_t family_group = -1;
    std::vector<Cell> candidate_ports;
};

struct SpokeResult {
    std::vector<Cell> path;
    std::vector<Bridge> bridges;
};

struct QueueNode {
    int32_t priority;
    int32_t cost;
    int32_t x;
    int32_t y;
    int8_t dir;
    uint32_t state_id;
};

struct QueueNodeGreater {
    bool operator()(const QueueNode& a, const QueueNode& b) const noexcept {
        if (a.priority != b.priority) return a.priority > b.priority;
        if (a.cost != b.cost) return a.cost > b.cost;
        if (a.x != b.x) return a.x > b.x;
        if (a.y != b.y) return a.y > b.y;
        return a.dir > b.dir;
    }
};

struct PersistentTile {
    uint8_t flags[PTILE_CELLS];
    uint8_t crossing_axis[PTILE_CELLS];
};

struct SearchTile {
    uint32_t seen_stamp[STILE_STATES];
    int32_t best_cost[STILE_STATES];
    int8_t prev_dir[STILE_STATES];
};

inline uint64_t pack_tile_key(int32_t tx, int32_t ty) noexcept {
    return (static_cast<uint64_t>(static_cast<uint32_t>(tx)) << 32) |
           static_cast<uint64_t>(static_cast<uint32_t>(ty));
}

// Reusable coarse tile directory: O(1) flat array for grids up to billions of cells,
// with automatic sparse hash-map fallback for astronomically large grids.
struct TileDirectory {
    bool use_flat = true;
    int32_t coarse_w = 0;
    int32_t coarse_h = 0;
    std::vector<int32_t> flat;
    std::vector<size_t> touched_slots;
    std::unordered_map<uint64_t, int32_t> sparse;

    void prepare(int32_t w, int32_t h) {
        clear();
        coarse_w = w;
        coarse_h = h;
        int64_t total = static_cast<int64_t>(w) * static_cast<int64_t>(h);
        if (total > 0 && total <= MAX_FLAT_COARSE_SLOTS) {
            use_flat = true;
            if (flat.size() < static_cast<size_t>(total)) {
                flat.resize(static_cast<size_t>(total), -1);
            }
        } else {
            use_flat = false;
        }
    }

    void clear() noexcept {
        if (use_flat) {
            for (size_t slot : touched_slots) {
                flat[slot] = -1;
            }
            touched_slots.clear();
        } else {
            sparse.clear();
        }
    }

    inline int32_t find(int32_t tx, int32_t ty) const noexcept {
        if (use_flat) {
            return flat[static_cast<size_t>(ty) * static_cast<size_t>(coarse_w) +
                        static_cast<size_t>(tx)];
        }
        auto it = sparse.find(pack_tile_key(tx, ty));
        return (it == sparse.end()) ? -1 : it->second;
    }

    inline void insert(int32_t tx, int32_t ty, int32_t tid) {
        if (use_flat) {
            size_t slot = static_cast<size_t>(ty) * static_cast<size_t>(coarse_w) +
                          static_cast<size_t>(tx);
            if (flat[slot] < 0) {
                touched_slots.push_back(slot);
            }
            flat[slot] = tid;
        } else {
            sparse.emplace(pack_tile_key(tx, ty), tid);
        }
    }
};

struct RouterWorkspace {
    uint32_t search_stamp_gen = 0;
    TileDirectory persistent_dir;
    std::vector<PersistentTile> persistent_tiles;
    size_t active_persistent_tiles = 0;

    TileDirectory search_dir;
    std::vector<SearchTile> search_tiles;
    size_t active_search_tiles = 0;

    std::vector<QueueNode> pending_storage;

    void prepare(int64_t width, int64_t height) {
        int32_t p_coarse_w = static_cast<int32_t>((width + PTILE_SIZE - 1) >> PTILE_SHIFT);
        int32_t p_coarse_h = static_cast<int32_t>((height + PTILE_SIZE - 1) >> PTILE_SHIFT);
        persistent_dir.prepare(p_coarse_w, p_coarse_h);
        active_persistent_tiles = 0;

        int32_t s_coarse_w = static_cast<int32_t>((width + STILE_SIZE - 1) >> STILE_SHIFT);
        int32_t s_coarse_h = static_cast<int32_t>((height + STILE_SIZE - 1) >> STILE_SHIFT);
        search_dir.prepare(s_coarse_w, s_coarse_h);
        active_search_tiles = 0;
    }

    void reset_search() noexcept {
        search_dir.clear();
        active_search_tiles = 0;
    }

    uint32_t next_search_generation() {
        ++search_stamp_gen;
        if (search_stamp_gen == 0) {
            for (SearchTile& tile : search_tiles) {
                std::memset(tile.seen_stamp, 0, sizeof(tile.seen_stamp));
            }
            search_stamp_gen = 1;
        }
        return search_stamp_gen;
    }
};

std::mutex g_workspace_mutex;
RouterWorkspace g_workspace;

inline uint8_t dir_axis(int8_t dir) noexcept {
    return (dir == 0 || dir == 2) ? 1 : 2;
}

inline uint8_t cell_axis(Cell a, Cell b) noexcept {
    return (a.y == b.y) ? 1 : 2;
}

inline int32_t manhattan(int32_t x1, int32_t y1, int32_t x2, int32_t y2) noexcept {
    return std::abs(x1 - x2) + std::abs(y1 - y2);
}

class GridRouter {
public:
    GridRouter(
        RouterWorkspace& ws,
        int32_t min_x,
        int32_t min_y,
        int32_t max_x,
        int32_t max_y,
        bool allow_crossings
    )
        : ws_(ws),
          min_x_(min_x),
          min_y_(min_y),
          max_x_(max_x),
          max_y_(max_y),
          allow_crossings_(allow_crossings) {
        int64_t width = static_cast<int64_t>(max_x) - static_cast<int64_t>(min_x) + 1;
        int64_t height = static_cast<int64_t>(max_y) - static_cast<int64_t>(min_y) + 1;
        ws_.prepare(width, height);
    }

    inline bool in_bounds(int32_t x, int32_t y) const noexcept {
        return x >= min_x_ && x <= max_x_ && y >= min_y_ && y <= max_y_;
    }

    inline int32_t find_persistent_tile(int32_t tx, int32_t ty) const noexcept {
        return ws_.persistent_dir.find(tx, ty);
    }

    inline int32_t get_or_create_persistent_tile(int32_t tx, int32_t ty) {
        int32_t tid = ws_.persistent_dir.find(tx, ty);
        if (tid >= 0) {
            return tid;
        }
        size_t idx = ws_.active_persistent_tiles++;
        if (idx >= ws_.persistent_tiles.size()) {
            ws_.persistent_tiles.emplace_back();
        }
        PersistentTile& tile = ws_.persistent_tiles[idx];
        std::memset(tile.flags, 0, sizeof(tile.flags));
        if (allow_crossings_) {
            std::memset(tile.crossing_axis, AXIS_NONE, sizeof(tile.crossing_axis));
        }
        tid = static_cast<int32_t>(idx);
        ws_.persistent_dir.insert(tx, ty, tid);
        return tid;
    }

    inline uint8_t read_flags(int32_t x, int32_t y) const noexcept {
        int32_t lx = x - min_x_;
        int32_t ly = y - min_y_;
        int32_t tid = find_persistent_tile(lx >> PTILE_SHIFT, ly >> PTILE_SHIFT);
        if (tid < 0) return 0;
        size_t lidx = (static_cast<size_t>(ly & PTILE_MASK) << PTILE_SHIFT) |
                      static_cast<size_t>(lx & PTILE_MASK);
        return ws_.persistent_tiles[static_cast<size_t>(tid)].flags[lidx];
    }

    inline void read_cell_state(
        int32_t x, int32_t y, uint8_t& out_flags, uint8_t& out_axis
    ) const noexcept {
        int32_t lx = x - min_x_;
        int32_t ly = y - min_y_;
        int32_t tid = find_persistent_tile(lx >> PTILE_SHIFT, ly >> PTILE_SHIFT);
        if (tid < 0) {
            out_flags = 0;
            out_axis = AXIS_NONE;
            return;
        }
        size_t lidx = (static_cast<size_t>(ly & PTILE_MASK) << PTILE_SHIFT) |
                      static_cast<size_t>(lx & PTILE_MASK);
        const PersistentTile& tile = ws_.persistent_tiles[static_cast<size_t>(tid)];
        out_flags = tile.flags[lidx];
        out_axis = allow_crossings_ ? tile.crossing_axis[lidx] : AXIS_NONE;
    }

    inline uint8_t& write_flags(int32_t x, int32_t y) {
        int32_t lx = x - min_x_;
        int32_t ly = y - min_y_;
        int32_t tid = get_or_create_persistent_tile(lx >> PTILE_SHIFT, ly >> PTILE_SHIFT);
        size_t lidx = (static_cast<size_t>(ly & PTILE_MASK) << PTILE_SHIFT) |
                      static_cast<size_t>(lx & PTILE_MASK);
        return ws_.persistent_tiles[static_cast<size_t>(tid)].flags[lidx];
    }

    inline uint8_t& write_crossing_axis(int32_t x, int32_t y) {
        int32_t lx = x - min_x_;
        int32_t ly = y - min_y_;
        int32_t tid = get_or_create_persistent_tile(lx >> PTILE_SHIFT, ly >> PTILE_SHIFT);
        size_t lidx = (static_cast<size_t>(ly & PTILE_MASK) << PTILE_SHIFT) |
                      static_cast<size_t>(lx & PTILE_MASK);
        return ws_.persistent_tiles[static_cast<size_t>(tid)].crossing_axis[lidx];
    }

    void mark_blocked(int32_t x, int32_t y) {
        if (in_bounds(x, y)) {
            write_flags(x, y) |= FLAG_BLOCKED;
        }
    }

    void mark_blocked_rect(Rect r) {
        int32_t x0 = std::max(r.x0, min_x_);
        int32_t x1 = std::min(r.x1, max_x_);
        int32_t y0 = std::max(r.y0, min_y_);
        int32_t y1 = std::min(r.y1, max_y_);
        if (x0 > x1 || y0 > y1) return;

        int32_t lx0 = x0 - min_x_;
        int32_t lx1 = x1 - min_x_;
        int32_t ly0 = y0 - min_y_;
        int32_t ly1 = y1 - min_y_;

        int32_t tx0 = lx0 >> PTILE_SHIFT;
        int32_t tx1 = lx1 >> PTILE_SHIFT;
        int32_t ty0 = ly0 >> PTILE_SHIFT;
        int32_t ty1 = ly1 >> PTILE_SHIFT;

        for (int32_t ty = ty0; ty <= ty1; ++ty) {
            int32_t tile_y_start = ty << PTILE_SHIFT;
            int32_t local_y0 = std::max(0, ly0 - tile_y_start);
            int32_t local_y1 = std::min(PTILE_MASK, ly1 - tile_y_start);
            for (int32_t tx = tx0; tx <= tx1; ++tx) {
                int32_t tile_x_start = tx << PTILE_SHIFT;
                int32_t local_x0 = std::max(0, lx0 - tile_x_start);
                int32_t local_x1 = std::min(PTILE_MASK, lx1 - tile_x_start);
                int32_t tid = get_or_create_persistent_tile(tx, ty);
                uint8_t* flags = ws_.persistent_tiles[static_cast<size_t>(tid)].flags;
                for (int32_t ly = local_y0; ly <= local_y1; ++ly) {
                    uint8_t* row = flags + (static_cast<size_t>(ly) << PTILE_SHIFT);
                    for (int32_t lx = local_x0; lx <= local_x1; ++lx) {
                        row[lx] |= FLAG_BLOCKED;
                    }
                }
            }
        }
    }

    // Returns -1 on success, or the failing task index on failure.
    int32_t route_all(
        const std::vector<SpokeTask>& tasks,
        std::vector<SpokeResult>& out_results
    ) {
        out_results.clear();
        out_results.reserve(tasks.size());
        std::vector<Cell> goals;
        std::vector<Cell> path;
        std::vector<Cell> family_trunk_cells;
        int32_t current_family_group = -1;

        for (size_t task_idx = 0; task_idx < tasks.size(); ++task_idx) {
            const SpokeTask& task = tasks[task_idx];
            if (!in_bounds(task.start.x, task.start.y)) {
                return static_cast<int32_t>(task_idx);
            }

            if (task.family_group < 0 || task.family_group != current_family_group) {
                family_trunk_cells.clear();
                current_family_group = task.family_group;
            }

            path.clear();
            bool found = false;

            goals.clear();
            for (Cell port : task.candidate_ports) {
                if (in_bounds(port.x, port.y) &&
                    !(read_flags(port.x, port.y) & FLAG_OCCUPIED)) {
                    goals.push_back(port);
                }
            }
            for (Cell trunk_cell : family_trunk_cells) {
                if (trunk_cell.x == task.start.x && trunk_cell.y == task.start.y) {
                    continue;
                }
                if (in_bounds(trunk_cell.x, trunk_cell.y) &&
                    !(read_flags(trunk_cell.x, trunk_cell.y) & FLAG_CROSSED)) {
                    goals.push_back(trunk_cell);
                }
            }
            if (goals.size() > 1) {
                std::sort(goals.begin(), goals.end(), cell_less);
                goals.erase(std::unique(goals.begin(), goals.end(), cell_eq), goals.end());
            }

            if (!goals.empty()) {
                if (allow_crossings_) {
                    found = a_star(
                        task.start,
                        task.initial_dir,
                        goals,
                        min_x_,
                        min_y_,
                        max_x_,
                        max_y_,
                        500000,
                        -1,
                        path
                    );
                } else {
                    constexpr int32_t search_margin = 64;
                    int32_t bx0 = task.start.x;
                    int32_t bx1 = task.start.x;
                    int32_t by0 = task.start.y;
                    int32_t by1 = task.start.y;
                    for (Cell goal : goals) {
                        if (goal.x < bx0) bx0 = goal.x;
                        if (goal.x > bx1) bx1 = goal.x;
                        if (goal.y < by0) by0 = goal.y;
                        if (goal.y > by1) by1 = goal.y;
                    }
                    int32_t lmin_x = std::max(min_x_, bx0 - search_margin);
                    int32_t lmin_y = std::max(min_y_, by0 - search_margin);
                    int32_t lmax_x = std::min(max_x_, bx1 + search_margin);
                    int32_t lmax_y = std::min(max_y_, by1 + search_margin);
                    found = a_star(
                        task.start,
                        task.initial_dir,
                        goals,
                        lmin_x,
                        lmin_y,
                        lmax_x,
                        lmax_y,
                        60000,
                        STRICT_DETOUR_BUDGET,
                        path
                    );
                }
            }

            if (!found || path.empty()) {
                return static_cast<int32_t>(task_idx);
            }

            SpokeResult result;
            if (allow_crossings_) {
                for (size_t i = 1; i + 1 < path.size(); ++i) {
                    uint8_t cflags = 0;
                    uint8_t existing_axis = AXIS_NONE;
                    read_cell_state(path[i].x, path[i].y, cflags, existing_axis);
                    uint8_t new_axis = cell_axis(path[i - 1], path[i]);
                    if ((existing_axis == 1 || existing_axis == 2) &&
                        new_axis != existing_axis &&
                        new_axis == cell_axis(path[i], path[i + 1])) {
                        result.bridges.push_back(Bridge{path[i].x, path[i].y, new_axis});
                        write_flags(path[i].x, path[i].y) |= FLAG_CROSSED;
                    }
                }

                for (size_t i = 0; i + 1 < path.size(); ++i) {
                    mark_occupied_edge(path[i], path[i + 1]);
                }

                uint8_t& first_axis = write_crossing_axis(path.front().x, path.front().y);
                if (first_axis == AXIS_NONE) {
                    first_axis = 0;
                }
                write_crossing_axis(path.back().x, path.back().y) = 0;
                for (size_t i = 1; i + 1 < path.size(); ++i) {
                    uint8_t before_axis = cell_axis(path[i - 1], path[i]);
                    uint8_t after_axis = cell_axis(path[i], path[i + 1]);
                    uint8_t& existing_axis = write_crossing_axis(path[i].x, path[i].y);
                    if ((existing_axis == 1 || existing_axis == 2) &&
                        before_axis == after_axis) {
                        existing_axis = static_cast<uint8_t>(existing_axis | before_axis);
                    } else if (existing_axis == AXIS_NONE) {
                        existing_axis = (before_axis == after_axis) ? before_axis : 0;
                    }
                }
            }

            for (Cell cell : path) {
                write_flags(cell.x, cell.y) |=
                    static_cast<uint8_t>(FLAG_OCCUPIED | FLAG_BLOCKED);
            }
            if (task.family_group >= 0 && path.size() >= 2) {
                for (size_t i = 1; i < path.size(); ++i) {
                    Cell cell = path[i];
                    if (std::abs(cell.x - task.start.x) < 3) {
                        continue;
                    }
                    if (read_flags(cell.x, cell.y) & FLAG_CROSSED) {
                        continue;
                    }
                    if (path[i - 1].x == cell.x ||
                        (i + 1 < path.size() && path[i + 1].x == cell.x)) {
                        family_trunk_cells.push_back(cell);
                    }
                }
            }
            result.path = path;
            out_results.push_back(std::move(result));
        }

        return -1;
    }

private:
    inline void mark_occupied_edge(Cell a, Cell b) {
        if (a.y == b.y) {
            int32_t lx = std::min(a.x, b.x);
            write_flags(lx, a.y) |= FLAG_EDGE_RIGHT;
        } else {
            int32_t ty = std::min(a.y, b.y);
            write_flags(a.x, ty) |= FLAG_EDGE_DOWN;
        }
    }

    static inline bool is_edge_occupied(
        uint8_t cur_flags, uint8_t next_flags, int8_t dir
    ) noexcept {
        switch (dir) {
            case 0:
                return (cur_flags & FLAG_EDGE_RIGHT) != 0;
            case 1:
                return (cur_flags & FLAG_EDGE_DOWN) != 0;
            case 2:
                return (next_flags & FLAG_EDGE_RIGHT) != 0;
            default:
                return (next_flags & FLAG_EDGE_DOWN) != 0;
        }
    }

    inline int32_t find_search_tile(int32_t x, int32_t y) const noexcept {
        int32_t lx = x - min_x_;
        int32_t ly = y - min_y_;
        return ws_.search_dir.find(lx >> STILE_SHIFT, ly >> STILE_SHIFT);
    }

    inline int32_t get_or_create_search_tile(int32_t x, int32_t y) {
        int32_t lx = x - min_x_;
        int32_t ly = y - min_y_;
        int32_t stx = lx >> STILE_SHIFT;
        int32_t sty = ly >> STILE_SHIFT;
        int32_t stid = ws_.search_dir.find(stx, sty);
        if (stid >= 0) {
            return stid;
        }
        size_t idx = ws_.active_search_tiles++;
        if (idx >= ws_.search_tiles.size()) {
            ws_.search_tiles.emplace_back();
            std::memset(
                ws_.search_tiles.back().seen_stamp,
                0,
                sizeof(ws_.search_tiles.back().seen_stamp)
            );
        }
        stid = static_cast<int32_t>(idx);
        ws_.search_dir.insert(stx, sty, stid);
        return stid;
    }

    inline uint32_t search_state_offset(int32_t x, int32_t y, int8_t dir) const noexcept {
        uint32_t lx = static_cast<uint32_t>(x - min_x_) & STILE_MASK;
        uint32_t ly = static_cast<uint32_t>(y - min_y_) & STILE_MASK;
        uint32_t local_cell = (ly << STILE_SHIFT) | lx;
        return (local_cell << 2) | static_cast<uint32_t>(dir);
    }

    bool a_star(
        Cell start,
        int8_t initial_dir,
        const std::vector<Cell>& goals,
        int32_t lmin_x,
        int32_t lmin_y,
        int32_t lmax_x,
        int32_t lmax_y,
        int32_t max_expansions,
        int32_t detour_budget,
        std::vector<Cell>& out_path
    ) {
        out_path.clear();

        int32_t goal_min_x = goals[0].x;
        int32_t goal_max_x = goals[0].x;
        int32_t goal_min_y = goals[0].y;
        int32_t goal_max_y = goals[0].y;
        for (Cell goal : goals) {
            if (goal.x < goal_min_x) goal_min_x = goal.x;
            if (goal.x > goal_max_x) goal_max_x = goal.x;
            if (goal.y < goal_min_y) goal_min_y = goal.y;
            if (goal.y > goal_max_y) goal_max_y = goal.y;
        }

        // Stack-resident goal bitmap for fast O(1) membership test.
        const bool compact_goals =
            (goal_max_x - goal_min_x) < 16 && (goal_max_y - goal_min_y) < 16;
        uint8_t goal_grid[256];
        if (compact_goals) {
            std::memset(goal_grid, 0, sizeof(goal_grid));
            for (Cell goal : goals) {
                goal_grid[((goal.y - goal_min_y) << 4) | (goal.x - goal_min_x)] = 1;
            }
        }

        const size_t goal_count = goals.size();
        const Cell* goal_ptr = goals.data();
        auto is_goal_cell = [&](int32_t x, int32_t y) -> bool {
            if (x < goal_min_x || x > goal_max_x || y < goal_min_y || y > goal_max_y) {
                return false;
            }
            if (compact_goals) {
                return goal_grid[((y - goal_min_y) << 4) | (x - goal_min_x)] != 0;
            }
            return std::binary_search(
                goal_ptr, goal_ptr + goal_count, Cell{x, y}, cell_less
            );
        };

        if (is_goal_cell(start.x, start.y)) {
            out_path.push_back(start);
            return true;
        }

        const bool use_bbox_heuristic = goal_count > 4;
        auto heuristic = [&](int32_t x, int32_t y) -> int32_t {
            if (use_bbox_heuristic) {
                int32_t dx = 0;
                if (x < goal_min_x) dx = goal_min_x - x;
                else if (x > goal_max_x) dx = x - goal_max_x;
                int32_t dy = 0;
                if (y < goal_min_y) dy = goal_min_y - y;
                else if (y > goal_max_y) dy = y - goal_max_y;
                return dx + dy;
            }
            int32_t best = manhattan(x, y, goal_ptr[0].x, goal_ptr[0].y);
            for (size_t i = 1; i < goal_count; ++i) {
                int32_t d = manhattan(x, y, goal_ptr[i].x, goal_ptr[i].y);
                if (d < best) best = d;
            }
            return best;
        };

        ws_.reset_search();
        const uint32_t cur_search_gen = ws_.next_search_generation();

        ws_.pending_storage.clear();
        std::priority_queue<QueueNode, std::vector<QueueNode>, QueueNodeGreater> pending(
            QueueNodeGreater{}, std::move(ws_.pending_storage)
        );

        const int32_t start_heuristic = heuristic(start.x, start.y);
        const bool has_max_cost = detour_budget >= 0;
        const int32_t max_cost = has_max_cost ? (start_heuristic + detour_budget) : 0;

        if (initial_dir >= 0 && initial_dir < 4) {
            int32_t stid = get_or_create_search_tile(start.x, start.y);
            uint32_t sidx = search_state_offset(start.x, start.y, initial_dir);
            SearchTile& st = ws_.search_tiles[static_cast<size_t>(stid)];
            st.seen_stamp[sidx] = cur_search_gen;
            st.best_cost[sidx] = 0;
            st.prev_dir[sidx] = -1;
        }

        pending.push(
            QueueNode{
                start_heuristic,
                0,
                start.x,
                start.y,
                initial_dir,
                START_STATE_ID,
            }
        );

        bool found = false;
        int32_t final_x = 0;
        int32_t final_y = 0;
        int8_t final_dir = -1;
        int32_t expansions = 0;

        while (!pending.empty()) {
            QueueNode node = pending.top();
            pending.pop();

            if (is_goal_cell(node.x, node.y)) {
                found = true;
                final_x = node.x;
                final_y = node.y;
                final_dir = node.dir;
                break;
            }
            if (node.state_id != START_STATE_ID) {
                const SearchTile& st = ws_.search_tiles[node.state_id >> 10];
                const uint32_t sidx = node.state_id & 1023u;
                if (st.seen_stamp[sidx] != cur_search_gen ||
                    node.cost != st.best_cost[sidx]) {
                    continue;
                }
            }
            ++expansions;
            if (expansions > max_expansions) {
                break;
            }

            uint8_t cur_flags = 0;
            uint8_t cur_axis = AXIS_NONE;
            if (allow_crossings_) {
                read_cell_state(node.x, node.y, cur_flags, cur_axis);
            }
            const bool cur_has_axis = allow_crossings_ && (cur_axis != AXIS_NONE);
            const uint8_t cur_crossing_dir =
                (cur_axis == 1) ? 2 : (cur_axis == 2 ? 1 : 0);
            const bool cur_crossed = (cur_flags & FLAG_CROSSED) != 0;

            for (int8_t dir = 0; dir < 4; ++dir) {
                int32_t nx = node.x + DX[dir];
                int32_t ny = node.y + DY[dir];
                if (nx < lmin_x || nx > lmax_x || ny < lmin_y || ny > lmax_y) {
                    continue;
                }
                uint8_t next_flags = 0;
                uint8_t next_axis = AXIS_NONE;
                if (allow_crossings_) {
                    read_cell_state(nx, ny, next_flags, next_axis);
                    if (is_edge_occupied(cur_flags, next_flags, dir)) {
                        continue;
                    }
                } else {
                    next_flags = read_flags(nx, ny);
                }
                const bool is_goal = is_goal_cell(nx, ny);
                const bool is_crossing = ((next_flags & FLAG_BLOCKED) != 0) && !is_goal;
                if (is_crossing) {
                    if (!allow_crossings_) {
                        continue;
                    }
                    if ((next_axis != 1 && next_axis != 2) ||
                        (next_flags & FLAG_CROSSED)) {
                        continue;
                    }
                }
                if (cur_has_axis) {
                    if (cur_crossing_dir == 0 ||
                        node.dir < 0 ||
                        node.dir > 3 ||
                        dir_axis(node.dir) != cur_crossing_dir ||
                        dir_axis(dir) != cur_crossing_dir ||
                        cur_crossed) {
                        continue;
                    }
                }

                int32_t next_cost =
                    node.cost
                    + STEP_COST
                    + ((node.dir != -1 && node.dir != dir) ? BEND_COST : 0)
                    + (is_crossing ? CROSSING_COST : 0);
                int32_t next_priority = next_cost + heuristic(nx, ny);
                if (has_max_cost && next_priority > max_cost) {
                    continue;
                }
                int32_t nstid = get_or_create_search_tile(nx, ny);
                uint32_t nsidx = search_state_offset(nx, ny, dir);
                SearchTile& nst = ws_.search_tiles[static_cast<size_t>(nstid)];
                if (nst.seen_stamp[nsidx] == cur_search_gen &&
                    next_cost >= nst.best_cost[nsidx]) {
                    continue;
                }
                nst.seen_stamp[nsidx] = cur_search_gen;
                nst.best_cost[nsidx] = next_cost;
                nst.prev_dir[nsidx] =
                    (node.state_id == START_STATE_ID) ? -1 : node.dir;
                uint32_t next_state =
                    (static_cast<uint32_t>(nstid) << 10) | nsidx;
                pending.push(
                    QueueNode{
                        next_priority,
                        next_cost,
                        nx,
                        ny,
                        dir,
                        next_state,
                    }
                );
            }
        }

        struct HeapAccess : std::priority_queue<QueueNode, std::vector<QueueNode>, QueueNodeGreater> {
            static std::vector<QueueNode> take(
                std::priority_queue<QueueNode, std::vector<QueueNode>, QueueNodeGreater>& q
            ) {
                return std::move(static_cast<HeapAccess&>(q).c);
            }
        };
        ws_.pending_storage = HeapAccess::take(pending);

        if (!found) {
            return false;
        }

        int32_t cx = final_x;
        int32_t cy = final_y;
        int8_t cdir = final_dir;
        while (true) {
            out_path.push_back(Cell{cx, cy});
            if (cdir < 0) {
                break;
            }
            int32_t stid = find_search_tile(cx, cy);
            uint32_t sidx = search_state_offset(cx, cy, cdir);
            int8_t pdir = ws_.search_tiles[static_cast<size_t>(stid)].prev_dir[sidx];
            cx -= DX[cdir];
            cy -= DY[cdir];
            cdir = pdir;
        }
        std::reverse(out_path.begin(), out_path.end());
        return true;
    }

    RouterWorkspace& ws_;
    int32_t min_x_;
    int32_t min_y_;
    int32_t max_x_;
    int32_t max_y_;
    bool allow_crossings_;
};

bool parse_cell(PyObject* item, Cell& out) {
    Py_ssize_t size = PySequence_Size(item);
    if (size < 0) return false;
    if (size != 2) {
        PyErr_SetString(PyExc_ValueError, "Cell must contain exactly 2 integers");
        return false;
    }
    PyObject* x_obj = PySequence_GetItem(item, 0);
    if (!x_obj) return false;
    PyObject* y_obj = PySequence_GetItem(item, 1);
    if (!y_obj) {
        Py_DECREF(x_obj);
        return false;
    }
    long x = PyLong_AsLong(x_obj);
    long y = PyLong_AsLong(y_obj);
    Py_DECREF(x_obj);
    Py_DECREF(y_obj);
    if (PyErr_Occurred()) return false;
    out.x = static_cast<int32_t>(x);
    out.y = static_cast<int32_t>(y);
    return true;
}

bool parse_rect(PyObject* item, Rect& out) {
    Py_ssize_t size = PySequence_Size(item);
    if (size < 0) return false;
    if (size != 4) {
        PyErr_SetString(PyExc_ValueError, "Rect must contain exactly 4 integers");
        return false;
    }
    long vals[4] = {0, 0, 0, 0};
    for (Py_ssize_t i = 0; i < 4; ++i) {
        PyObject* elem = PySequence_GetItem(item, i);
        if (!elem) return false;
        vals[i] = PyLong_AsLong(elem);
        Py_DECREF(elem);
        if (PyErr_Occurred()) return false;
    }
    out.x0 = static_cast<int32_t>(vals[0]);
    out.y0 = static_cast<int32_t>(vals[1]);
    out.x1 = static_cast<int32_t>(vals[2]);
    out.y1 = static_cast<int32_t>(vals[3]);
    return true;
}

PyObject* py_route_spokes(PyObject* /*self*/, PyObject* args) {
    int min_x = 0, min_y = 0, max_x = 0, max_y = 0;
    PyObject* blocked_rects_obj = nullptr;
    PyObject* blocked_cells_obj = nullptr;
    PyObject* tasks_obj = nullptr;
    int allow_crossings_int = 0;

    if (!PyArg_ParseTuple(
            args,
            "(iiii)OOOp",
            &min_x,
            &min_y,
            &max_x,
            &max_y,
            &blocked_rects_obj,
            &blocked_cells_obj,
            &tasks_obj,
            &allow_crossings_int
        )) {
        return nullptr;
    }

    int64_t width = static_cast<int64_t>(max_x) - static_cast<int64_t>(min_x) + 1;
    int64_t height = static_cast<int64_t>(max_y) - static_cast<int64_t>(min_y) + 1;
    if (width <= 0 || height <= 0) {
        Py_RETURN_NONE;
    }

    std::vector<Rect> blocked_rects;
    PyObject* rects_iter = PyObject_GetIter(blocked_rects_obj);
    if (!rects_iter) return nullptr;
    while (PyObject* item = PyIter_Next(rects_iter)) {
        Rect rect{};
        bool ok = parse_rect(item, rect);
        Py_DECREF(item);
        if (!ok) {
            Py_DECREF(rects_iter);
            return nullptr;
        }
        blocked_rects.push_back(rect);
    }
    Py_DECREF(rects_iter);
    if (PyErr_Occurred()) return nullptr;

    std::vector<Cell> blocked_cells;
    PyObject* cells_iter = PyObject_GetIter(blocked_cells_obj);
    if (!cells_iter) return nullptr;
    while (PyObject* item = PyIter_Next(cells_iter)) {
        Cell cell{};
        bool ok = parse_cell(item, cell);
        Py_DECREF(item);
        if (!ok) {
            Py_DECREF(cells_iter);
            return nullptr;
        }
        blocked_cells.push_back(cell);
    }
    Py_DECREF(cells_iter);
    if (PyErr_Occurred()) return nullptr;

    Py_ssize_t task_count = PySequence_Size(tasks_obj);
    if (task_count < 0) return nullptr;
    std::vector<SpokeTask> tasks;
    tasks.reserve(static_cast<size_t>(task_count));

    for (Py_ssize_t i = 0; i < task_count; ++i) {
        PyObject* entry = PySequence_GetItem(tasks_obj, i);
        if (!entry) return nullptr;
        Py_ssize_t entry_size = PySequence_Size(entry);
        if (entry_size < 0) {
            Py_DECREF(entry);
            return nullptr;
        }
        if (entry_size != 2 && entry_size != 3 && entry_size != 4) {
            Py_DECREF(entry);
            PyErr_SetString(
                PyExc_ValueError,
                "Each task must be (start_cell, candidate_ports), "
                "(start_cell, initial_dir, candidate_ports), or "
                "(start_cell, initial_dir, candidate_ports, family_group)"
            );
            return nullptr;
        }
        SpokeTask task;
        PyObject* start_obj = PySequence_GetItem(entry, 0);
        if (!start_obj) {
            Py_DECREF(entry);
            return nullptr;
        }
        bool ok_start = parse_cell(start_obj, task.start);
        Py_DECREF(start_obj);
        if (!ok_start) {
            Py_DECREF(entry);
            return nullptr;
        }
        PyObject* ports_obj = nullptr;
        if (entry_size >= 3) {
            PyObject* dir_obj = PySequence_GetItem(entry, 1);
            if (!dir_obj) {
                Py_DECREF(entry);
                return nullptr;
            }
            long dir_val = PyLong_AsLong(dir_obj);
            Py_DECREF(dir_obj);
            if (PyErr_Occurred()) {
                Py_DECREF(entry);
                return nullptr;
            }
            task.initial_dir = static_cast<int8_t>(dir_val);
            if (entry_size == 4) {
                PyObject* group_obj = PySequence_GetItem(entry, 3);
                if (!group_obj) {
                    Py_DECREF(entry);
                    return nullptr;
                }
                long group_val = PyLong_AsLong(group_obj);
                Py_DECREF(group_obj);
                if (PyErr_Occurred()) {
                    Py_DECREF(entry);
                    return nullptr;
                }
                task.family_group = static_cast<int32_t>(group_val);
            }
            ports_obj = PySequence_GetItem(entry, 2);
        } else {
            task.initial_dir = -1;
            ports_obj = PySequence_GetItem(entry, 1);
        }
        Py_DECREF(entry);
        if (!ports_obj) return nullptr;
        Py_ssize_t port_count = PySequence_Size(ports_obj);
        if (port_count < 0) {
            Py_DECREF(ports_obj);
            return nullptr;
        }
        task.candidate_ports.reserve(static_cast<size_t>(port_count));
        for (Py_ssize_t j = 0; j < port_count; ++j) {
            PyObject* port_obj = PySequence_GetItem(ports_obj, j);
            if (!port_obj) {
                Py_DECREF(ports_obj);
                return nullptr;
            }
            Cell port{};
            bool ok_port = parse_cell(port_obj, port);
            Py_DECREF(port_obj);
            if (!ok_port) {
                Py_DECREF(ports_obj);
                return nullptr;
            }
            task.candidate_ports.push_back(port);
        }
        Py_DECREF(ports_obj);
        tasks.push_back(std::move(task));
    }

    std::vector<SpokeResult> results;
    int32_t failed_index = -1;
    bool alloc_failed = false;
    const bool allow_crossings = allow_crossings_int != 0;

    Py_BEGIN_ALLOW_THREADS
    try {
        std::lock_guard<std::mutex> lock(g_workspace_mutex);
        GridRouter router(g_workspace, min_x, min_y, max_x, max_y, allow_crossings);
        for (Rect rect : blocked_rects) {
            router.mark_blocked_rect(rect);
        }
        for (Cell cell : blocked_cells) {
            router.mark_blocked(cell.x, cell.y);
        }
        failed_index = router.route_all(tasks, results);
    } catch (const std::bad_alloc&) {
        alloc_failed = true;
    }
    Py_END_ALLOW_THREADS

    if (alloc_failed) {
        return PyErr_NoMemory();
    }

    if (failed_index >= 0) {
        return Py_BuildValue("(Oi)", Py_False, static_cast<int>(failed_index));
    }

    PyObject* py_results = PyList_New(static_cast<Py_ssize_t>(results.size()));
    if (!py_results) return nullptr;

    for (size_t i = 0; i < results.size(); ++i) {
        const SpokeResult& res = results[i];
        PyObject* py_path = PyList_New(static_cast<Py_ssize_t>(res.path.size()));
        if (!py_path) {
            Py_DECREF(py_results);
            return nullptr;
        }
        for (size_t j = 0; j < res.path.size(); ++j) {
            PyObject* pt = Py_BuildValue("(ii)", res.path[j].x, res.path[j].y);
            if (!pt) {
                Py_DECREF(py_path);
                Py_DECREF(py_results);
                return nullptr;
            }
            if (PyList_SetItem(py_path, static_cast<Py_ssize_t>(j), pt) < 0) {
                Py_DECREF(py_path);
                Py_DECREF(py_results);
                return nullptr;
            }
        }

        PyObject* py_bridges = PyList_New(static_cast<Py_ssize_t>(res.bridges.size()));
        if (!py_bridges) {
            Py_DECREF(py_path);
            Py_DECREF(py_results);
            return nullptr;
        }
        for (size_t j = 0; j < res.bridges.size(); ++j) {
            const Bridge& b = res.bridges[j];
            PyObject* br = Py_BuildValue(
                "(iis)", b.x, b.y, b.orientation == 1 ? "horizontal" : "vertical"
            );
            if (!br) {
                Py_DECREF(py_bridges);
                Py_DECREF(py_path);
                Py_DECREF(py_results);
                return nullptr;
            }
            if (PyList_SetItem(py_bridges, static_cast<Py_ssize_t>(j), br) < 0) {
                Py_DECREF(py_bridges);
                Py_DECREF(py_path);
                Py_DECREF(py_results);
                return nullptr;
            }
        }

        PyObject* pair = PyTuple_New(2);
        if (!pair) {
            Py_DECREF(py_bridges);
            Py_DECREF(py_path);
            Py_DECREF(py_results);
            return nullptr;
        }
        PyTuple_SetItem(pair, 0, py_path);
        PyTuple_SetItem(pair, 1, py_bridges);
        PyList_SetItem(py_results, static_cast<Py_ssize_t>(i), pair);
    }

    PyObject* output = PyTuple_New(2);
    if (!output) {
        Py_DECREF(py_results);
        return nullptr;
    }
    Py_INCREF(Py_True);
    PyTuple_SetItem(output, 0, Py_True);
    PyTuple_SetItem(output, 1, py_results);
    return output;
}

PyMethodDef module_methods[] = {
    {
        "route_spokes",
        py_route_spokes,
        METH_VARARGS,
        "Route all family spokes on a 2D orthogonal grid using paged C++17 A*.",
    },
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef module_def = {
    PyModuleDef_HEAD_INIT,
    "_graph_routing_cpp",
    "C++17 paged-grid accelerator for orthogonal family graph connector routing.",
    -1,
    module_methods,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
};

}  // namespace

PyMODINIT_FUNC PyInit__graph_routing_cpp(void) {
    return PyModule_Create(&module_def);
}
