#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <new>
#include <queue>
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
constexpr int64_t MAX_GRID_CELLS = 16000000;

struct Cell {
    int32_t x;
    int32_t y;
};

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
    int32_t state_id;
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

struct RouterWorkspace {
    uint32_t goal_stamp_gen = 0;
    uint32_t search_stamp_gen = 0;
    std::vector<uint8_t> flags;
    std::vector<uint8_t> crossing_axis;
    std::vector<uint32_t> goal_stamp;
    std::vector<uint32_t> seen_stamp;
    std::vector<int32_t> best_cost;
    std::vector<int8_t> prev_dir;
    std::vector<QueueNode> pending_storage;

    void prepare(size_t num_cells, bool allow_crossings) {
        size_t num_states = num_cells * 4 + 1;
        if (flags.size() < num_cells) {
            flags.resize(num_cells, 0);
        }
        std::memset(flags.data(), 0, num_cells);

        if (allow_crossings) {
            if (crossing_axis.size() < num_cells) {
                crossing_axis.resize(num_cells, AXIS_NONE);
            }
            std::memset(crossing_axis.data(), AXIS_NONE, num_cells);
        }

        if (goal_stamp.size() < num_cells) {
            goal_stamp.resize(num_cells, 0);
        }
        if (seen_stamp.size() < num_states) {
            seen_stamp.resize(num_states, 0);
        }
        if (best_cost.size() < num_states) {
            best_cost.resize(num_states);
        }
        if (prev_dir.size() < num_states) {
            prev_dir.resize(num_states);
        }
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
          width_(max_x - min_x + 1),
          height_(max_y - min_y + 1),
          num_cells_(static_cast<size_t>(width_) * static_cast<size_t>(height_)),
          start_state_id_(static_cast<int32_t>(num_cells_ * 4)) {
        ws_.prepare(num_cells_, allow_crossings);
    }

    inline bool in_bounds(int32_t x, int32_t y) const noexcept {
        return x >= min_x_ && x <= max_x_ && y >= min_y_ && y <= max_y_;
    }

    inline size_t cell_index(int32_t x, int32_t y) const noexcept {
        return static_cast<size_t>(y - min_y_) * static_cast<size_t>(width_) +
               static_cast<size_t>(x - min_x_);
    }

    void mark_blocked(int32_t x, int32_t y) noexcept {
        if (in_bounds(x, y)) {
            ws_.flags[cell_index(x, y)] |= FLAG_BLOCKED;
        }
    }

    void mark_blocked_rect(Rect r) noexcept {
        int32_t x0 = std::max(r.x0, min_x_);
        int32_t x1 = std::min(r.x1, max_x_);
        int32_t y0 = std::max(r.y0, min_y_);
        int32_t y1 = std::min(r.y1, max_y_);
        if (x0 > x1 || y0 > y1) return;
        uint8_t* flags = ws_.flags.data();
        const size_t w = static_cast<size_t>(width_);
        const size_t span = static_cast<size_t>(x1 - x0 + 1);
        for (int32_t y = y0; y <= y1; ++y) {
            uint8_t* row = flags + static_cast<size_t>(y - min_y_) * w +
                           static_cast<size_t>(x0 - min_x_);
            for (size_t i = 0; i < span; ++i) {
                row[i] |= FLAG_BLOCKED;
            }
        }
    }

    // Returns -1 on success, or the failing task index on failure.
    int32_t route_all(
        const std::vector<SpokeTask>& tasks,
        bool allow_crossings,
        std::vector<SpokeResult>& out_results
    ) {
        out_results.clear();
        out_results.reserve(tasks.size());
        std::vector<Cell> goals;
        std::vector<Cell> path;
        uint8_t* flags = ws_.flags.data();
        uint8_t* crossing_axis = allow_crossings ? ws_.crossing_axis.data() : nullptr;

        for (size_t task_idx = 0; task_idx < tasks.size(); ++task_idx) {
            const SpokeTask& task = tasks[task_idx];
            if (!in_bounds(task.start.x, task.start.y)) {
                return static_cast<int32_t>(task_idx);
            }

            path.clear();
            bool found = false;

            goals.clear();
            for (Cell port : task.candidate_ports) {
                if (in_bounds(port.x, port.y) &&
                    !(flags[cell_index(port.x, port.y)] & FLAG_OCCUPIED)) {
                    goals.push_back(port);
                }
            }

            if (!goals.empty()) {
                if (allow_crossings) {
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
                        true,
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
                        false,
                        path
                    );
                }
            }

            if (!found || path.empty()) {
                return static_cast<int32_t>(task_idx);
            }

            SpokeResult result;
            if (allow_crossings) {
                for (size_t i = 1; i + 1 < path.size(); ++i) {
                    size_t cidx = cell_index(path[i].x, path[i].y);
                    uint8_t existing_axis = crossing_axis[cidx];
                    uint8_t new_axis = cell_axis(path[i - 1], path[i]);
                    if ((existing_axis == 1 || existing_axis == 2) &&
                        new_axis != existing_axis &&
                        new_axis == cell_axis(path[i], path[i + 1])) {
                        result.bridges.push_back(Bridge{path[i].x, path[i].y, new_axis});
                        flags[cidx] |= FLAG_CROSSED;
                    }
                }

                for (size_t i = 0; i + 1 < path.size(); ++i) {
                    mark_occupied_edge(path[i], path[i + 1]);
                }

                size_t first_idx = cell_index(path.front().x, path.front().y);
                if (crossing_axis[first_idx] == AXIS_NONE) {
                    crossing_axis[first_idx] = 0;
                }
                size_t last_idx = cell_index(path.back().x, path.back().y);
                if (crossing_axis[last_idx] == AXIS_NONE) {
                    crossing_axis[last_idx] = 0;
                }
                for (size_t i = 1; i + 1 < path.size(); ++i) {
                    size_t cidx = cell_index(path[i].x, path[i].y);
                    uint8_t before_axis = cell_axis(path[i - 1], path[i]);
                    uint8_t after_axis = cell_axis(path[i], path[i + 1]);
                    uint8_t existing_axis = crossing_axis[cidx];
                    if ((existing_axis == 1 || existing_axis == 2) &&
                        before_axis == after_axis) {
                        crossing_axis[cidx] = static_cast<uint8_t>(existing_axis | before_axis);
                    } else if (existing_axis == AXIS_NONE) {
                        crossing_axis[cidx] = (before_axis == after_axis) ? before_axis : 0;
                    }
                }
            }

            for (Cell cell : path) {
                size_t cidx = cell_index(cell.x, cell.y);
                flags[cidx] |= static_cast<uint8_t>(FLAG_OCCUPIED | FLAG_BLOCKED);
            }
            result.path = path;
            out_results.push_back(std::move(result));
        }

        return -1;
    }

private:
    inline void mark_occupied_edge(Cell a, Cell b) noexcept {
        uint8_t* flags = ws_.flags.data();
        if (a.y == b.y) {
            int32_t lx = std::min(a.x, b.x);
            flags[cell_index(lx, a.y)] |= FLAG_EDGE_RIGHT;
        } else {
            int32_t ty = std::min(a.y, b.y);
            flags[cell_index(a.x, ty)] |= FLAG_EDGE_DOWN;
        }
    }

    inline bool is_edge_occupied(
        const uint8_t* flags, size_t cidx, size_t nidx, int8_t dir
    ) const noexcept {
        switch (dir) {
            case 0:
                return (flags[cidx] & FLAG_EDGE_RIGHT) != 0;
            case 1:
                return (flags[cidx] & FLAG_EDGE_DOWN) != 0;
            case 2:
                return (flags[nidx] & FLAG_EDGE_RIGHT) != 0;
            default:
                return (flags[nidx] & FLAG_EDGE_DOWN) != 0;
        }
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
        bool allow_crossings,
        std::vector<Cell>& out_path
    ) {
        out_path.clear();
        ++ws_.goal_stamp_gen;
        if (ws_.goal_stamp_gen == 0) {
            std::fill(ws_.goal_stamp.begin(), ws_.goal_stamp.end(), 0);
            ws_.goal_stamp_gen = 1;
        }
        const uint32_t cur_goal_gen = ws_.goal_stamp_gen;
        uint32_t* goal_stamp = ws_.goal_stamp.data();

        int32_t goal_min_x = goals[0].x;
        int32_t goal_max_x = goals[0].x;
        int32_t goal_min_y = goals[0].y;
        int32_t goal_max_y = goals[0].y;
        for (Cell goal : goals) {
            goal_stamp[cell_index(goal.x, goal.y)] = cur_goal_gen;
            if (goal.x < goal_min_x) goal_min_x = goal.x;
            if (goal.x > goal_max_x) goal_max_x = goal.x;
            if (goal.y < goal_min_y) goal_min_y = goal.y;
            if (goal.y > goal_max_y) goal_max_y = goal.y;
        }

        size_t start_cidx = cell_index(start.x, start.y);
        if (goal_stamp[start_cidx] == cur_goal_gen) {
            out_path.push_back(start);
            return true;
        }

        const bool use_bbox_heuristic = goals.size() > 4;
        const size_t goal_count = goals.size();
        const Cell* goal_ptr = goals.data();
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

        ++ws_.search_stamp_gen;
        if (ws_.search_stamp_gen == 0) {
            std::fill(ws_.seen_stamp.begin(), ws_.seen_stamp.end(), 0);
            ws_.search_stamp_gen = 1;
        }
        const uint32_t cur_search_gen = ws_.search_stamp_gen;

        const uint8_t* flags = ws_.flags.data();
        const uint8_t* crossing_axis = allow_crossings ? ws_.crossing_axis.data() : nullptr;
        uint32_t* seen_stamp = ws_.seen_stamp.data();
        int32_t* best_cost = ws_.best_cost.data();
        int8_t* prev_dir = ws_.prev_dir.data();

        ws_.pending_storage.clear();
        std::priority_queue<QueueNode, std::vector<QueueNode>, QueueNodeGreater> pending(
            QueueNodeGreater{}, std::move(ws_.pending_storage)
        );

        const int32_t start_heuristic = heuristic(start.x, start.y);
        const bool has_max_cost = detour_budget >= 0;
        const int32_t max_cost = has_max_cost ? (start_heuristic + detour_budget) : 0;

        seen_stamp[start_state_id_] = cur_search_gen;
        best_cost[start_state_id_] = 0;
        prev_dir[start_state_id_] = -1;
        if (initial_dir >= 0 && initial_dir < 4) {
            size_t alias_state = start_cidx * 4 + static_cast<size_t>(initial_dir);
            seen_stamp[alias_state] = cur_search_gen;
            best_cost[alias_state] = 0;
            prev_dir[alias_state] = -1;
        }
        pending.push(
            QueueNode{
                start_heuristic,
                0,
                start.x,
                start.y,
                initial_dir,
                start_state_id_,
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

            size_t cidx = cell_index(node.x, node.y);
            if (goal_stamp[cidx] == cur_goal_gen) {
                found = true;
                final_x = node.x;
                final_y = node.y;
                final_dir = node.dir;
                break;
            }
            if (seen_stamp[node.state_id] != cur_search_gen ||
                node.cost != best_cost[node.state_id]) {
                continue;
            }
            ++expansions;
            if (expansions > max_expansions) {
                break;
            }

            const uint8_t cur_axis = allow_crossings ? crossing_axis[cidx] : AXIS_NONE;
            const bool cur_has_axis = allow_crossings && (cur_axis != AXIS_NONE);
            const uint8_t cur_crossing_dir =
                (cur_axis == 1) ? 2 : (cur_axis == 2 ? 1 : 0);
            const bool cur_crossed = (flags[cidx] & FLAG_CROSSED) != 0;

            for (int8_t dir = 0; dir < 4; ++dir) {
                int32_t nx = node.x + DX[dir];
                int32_t ny = node.y + DY[dir];
                if (nx < lmin_x || nx > lmax_x || ny < lmin_y || ny > lmax_y) {
                    continue;
                }
                size_t nidx = cell_index(nx, ny);
                if (allow_crossings && is_edge_occupied(flags, cidx, nidx, dir)) {
                    continue;
                }
                const bool is_goal = (goal_stamp[nidx] == cur_goal_gen);
                const bool is_crossing = ((flags[nidx] & FLAG_BLOCKED) != 0) && !is_goal;
                if (is_crossing) {
                    if (!allow_crossings) {
                        continue;
                    }
                    uint8_t next_axis = crossing_axis[nidx];
                    if ((next_axis != 1 && next_axis != 2) ||
                        (flags[nidx] & FLAG_CROSSED)) {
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
                int32_t next_state = static_cast<int32_t>(nidx * 4 + static_cast<size_t>(dir));
                if (seen_stamp[next_state] == cur_search_gen &&
                    next_cost >= best_cost[next_state]) {
                    continue;
                }
                seen_stamp[next_state] = cur_search_gen;
                best_cost[next_state] = next_cost;
                prev_dir[next_state] =
                    (node.state_id == start_state_id_) ? -1 : node.dir;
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
            size_t state = cell_index(cx, cy) * 4 + static_cast<size_t>(cdir);
            int8_t pdir = prev_dir[state];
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
    int32_t width_;
    int32_t height_;
    size_t num_cells_;
    int32_t start_state_id_;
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
    if (width <= 0 || height <= 0 || width * height > MAX_GRID_CELLS) {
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
        if (entry_size != 2 && entry_size != 3) {
            Py_DECREF(entry);
            PyErr_SetString(
                PyExc_ValueError,
                "Each task must be (start_cell, candidate_ports) or (start_cell, initial_dir, candidate_ports)"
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
        if (entry_size == 3) {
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
        failed_index = router.route_all(tasks, allow_crossings, results);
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
        "Route all family spokes on a 2D orthogonal grid using C++17 A*.",
    },
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef module_def = {
    PyModuleDef_HEAD_INIT,
    "_graph_routing_cpp",
    "C++17 accelerator for orthogonal family graph connector routing.",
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
