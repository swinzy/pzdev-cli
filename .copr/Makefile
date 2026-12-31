# COPR's "make srpm" method. GitHub's own archives have no submodules, so the sources are packed here: from the commit
# that is checked out and those that it names for the submodules, and only what the package needs.
version = $(shell sed -n 's/^Version: *//p' "$(spec)")
# In COPR the repository belongs to another user.
git = git -c safe.directory='*'

srpm:
	dnf -y install git-core rpm-build
	$(git) archive --prefix=pz-dev-$(version)/ -o "$(outdir)/pz-dev-$(version).tar.gz" HEAD LICENSE README.md packaging pzdev tests
	$(git) -C pzdev-bridge archive --prefix=pzdev-bridge/ -o "$(outdir)/pzdev-bridge.tar.gz" $$($(git) rev-parse HEAD:pzdev-bridge) LICENSE mod
	$(git) -C pzserver-cli archive --prefix=pzserver-cli/ -o "$(outdir)/pzserver-tests.tar.gz" $$($(git) rev-parse HEAD:pzserver-cli) LICENSE tests/fake_java.py
	rpmbuild -bs --define "_sourcedir $(outdir)" --define "_srcrpmdir $(outdir)" "$(spec)"
