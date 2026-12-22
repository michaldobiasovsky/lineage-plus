%global debug_package %{nil}
%define _build_id_links none

%{!?app_version: %define app_version 0.0.3}
%{!?stage_dir: %define stage_dir %{_sourcedir}/stage}

Name:           lineage-plus
Version:        %{app_version}
Release:        1
Summary:        Local family tree editor (Lineage+ / Rodokmen+)
License:        MIT
URL:            https://github.com/michaldobiasovsky/lineage-plus

Provides:       rodokmen-plus = %{version}-%{release}
Obsoletes:      rodokmen-plus < 1.0

AutoReqProv:    no
Requires:       python3 >= 3.11
Requires:       python3-tkinter
Requires:       python3-pillow
Requires:       python3-pillow-tk
Requires:       python3-reportlab
Requires:       python3-packaging
Requires:       libstdc++

%description
Lineage+ (Rodokmen+ in Czech) is a local desktop application for creating,
exploring, and exporting family trees to PDF using standalone .lineage
(and legacy .rodokmen) database files.

%install
rm -rf %{buildroot}
mkdir -p %{buildroot}%{_libdir}/lineage-plus
mkdir -p %{buildroot}%{_bindir}
mkdir -p %{buildroot}%{_datadir}/applications
mkdir -p %{buildroot}%{_datadir}/icons/hicolor/256x256/apps
mkdir -p %{buildroot}%{_datadir}/mime/packages

cp -a %{stage_dir}/app/. %{buildroot}%{_libdir}/lineage-plus/

cat > %{buildroot}%{_bindir}/lineage-plus <<EOF
#!/bin/sh
export PYTHONPATH="%{_libdir}/lineage-plus:%{_libdir}/lineage-plus/vendor\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/python3 -s %{_libdir}/lineage-plus/main.py "\$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/lineage-plus

install -m 0644 %{stage_dir}/desktop/lineage-plus.desktop \
    %{buildroot}%{_datadir}/applications/lineage-plus.desktop
install -m 0644 %{stage_dir}/desktop/lineage-plus.png \
    %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/lineage-plus.png
install -m 0644 %{stage_dir}/desktop/lineage-plus.xml \
    %{buildroot}%{_datadir}/mime/packages/lineage-plus.xml

%post
/usr/bin/update-desktop-database %{_datadir}/applications >/dev/null 2>&1 || :
/usr/bin/update-mime-database %{_datadir}/mime >/dev/null 2>&1 || :
/usr/bin/gtk-update-icon-cache -f -t %{_datadir}/icons/hicolor >/dev/null 2>&1 || :

%postun
/usr/bin/update-desktop-database %{_datadir}/applications >/dev/null 2>&1 || :
/usr/bin/update-mime-database %{_datadir}/mime >/dev/null 2>&1 || :
/usr/bin/gtk-update-icon-cache -f -t %{_datadir}/icons/hicolor >/dev/null 2>&1 || :

%files
%{_bindir}/lineage-plus
%{_libdir}/lineage-plus
%{_datadir}/applications/lineage-plus.desktop
%{_datadir}/icons/hicolor/256x256/apps/lineage-plus.png
%{_datadir}/mime/packages/lineage-plus.xml

%changelog
* Tue Dec 22 2026 Michal Dobiášovský - %{app_version}-1
- Renamed package to lineage-plus (Lineage+ / Rodokmen+) with EN/CS localization and .lineage + .rodokmen MIME support.
