# Not in site-packages: "test --container" mounts this folder into a container with another Python.
%global pylib %{_datadir}/pz-dev
%global pzserver (pz-server >= 0.2.0 with pz-server < 0.3)

Name:           pz-dev
Version:        0.1.0
Release:        1%{?dist}
Summary:        Develop and test Project Zomboid mods

License:        MIT
URL:            https://github.com/swinzy/pzdev-cli
# .copr/Makefile makes these from the commits that the repository names. They leave out the logos, which are not MIT.
Source0:        pz-dev-%{version}.tar.gz
Source1:        pzdev-bridge.tar.gz
# Only a stand-in for the game, for the tests
Source2:        pzserver-tests.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel >= 3.11
# For the tests
BuildRequires:  %{pzserver}
BuildRequires:  procps-ng

Requires:       python3 >= 3.11
Requires:       %{pzserver}
# Only for "test --container"
Recommends:     podman

%description
For developing Project Zomboid (Build 42) mods: runs several clients side by
side, installs mods in them, prepares mods for the Workshop, runs test servers,
and tests mods automatically in the game.

It does not include or download the game. It is not affiliated with or endorsed
by The Indie Stone.

%prep
%setup -q -a 1 -a 2
# The logo is not in the package.
sed -i -e '/^<p align="center">$/,/^$/d' -e 's/, except for the logo: see .*/./' README.md
if grep -i logo README.md; then exit 1; fi

%build
sed 's|@DATADIR@|%{_datadir}|g' packaging/pz-dev.in > pz-dev
if grep @ pz-dev; then exit 1; fi
grep -qx '__version__ = "%{version}"' pzdev/__init__.py

%install
install -Dpm 755 pz-dev %{buildroot}%{_bindir}/pz-dev
install -d %{buildroot}%{pylib}/pzdev
install -pm 644 pzdev/*.py %{buildroot}%{pylib}/pzdev/
# Before the image is there: its Python file runs only in the container, and its folder must not get a __pycache__.
%py_byte_compile %{python3} %{buildroot}%{pylib}
install -d %{buildroot}%{pylib}/pzdev/desktop_image
install -pm 644 pzdev/desktop_image/* %{buildroot}%{pylib}/pzdev/desktop_image/
cp -r pzdev-bridge/mod/pzdev-bridge %{buildroot}%{pylib}/pzdev/bridge_mod

%check
# The installed files, with the installed pz-server
mkdir -p check/pzserver-cli
cp -r tests check/
cp -r pzserver-cli/tests check/pzserver-cli/
ln -s %{buildroot}%{pylib}/pzdev check/pzdev
ln -s %{_datadir}/pz-server/pzserver check/pzserver-cli/pzserver
cd check/tests
printf '%s\n' test_*.py | xargs -P 4 -n 1 %{python3} -m unittest

%files
%license LICENSE
%doc README.md
%{_bindir}/pz-dev
%{pylib}/

%changelog
* Thu Dec 31 2026 Stephen Zhang <git-noreply@swz.dev> - 0.1.0-1
- First package
