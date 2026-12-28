# pz-dev

For developing Project Zomboid (Build 42) mods on Linux: runs several clients side by side, installs mods in them, and prepares mods for the Workshop. It can run test servers too.

**Early version.** Servers and mods are tested with game version 42.23.0. Two clients at once, with Steam, are tried by hand.

## Install
It needs Python 3.11 or later and the game. **For clients only, you don't need the dedicated server or `pz-server`.** To build it, fetch the submodule `pzserver-cli` first; the result is a single file with everything in it.

```bash
git submodule update --init
python3 build.py
install dist/pz-dev ~/.local/bin/
```

| Variable | Meaning | Default |
|---|---|---|
| `PZDEV_SOURCE` | where a relative mod path starts; `./` and `../` always start at the current folder | the current folder |
| `PZDEV_HOME` | where the clients and servers are kept | `~/.local/share/pz-dev` |
| `PZDEV_ZOMBOID` | data folder of the real client | `~/Zomboid` |

## Clients
A client has its own saves, mods and settings. All clients share the game files, which `pz-dev` never changes. `main` is your real client; `pz-dev` starts it through Steam and never deletes it.

```bash
pz-dev list
pz-dev create client test1                 # uses the game that Steam installed, or program=FOLDER
pz-dev edit test1                          # show the settings
pz-dev edit test1 memory=4g steam=off
pz-dev start test1
pz-dev log test1 -f
pz-dev stop test1
pz-dev delete test1
```

- **Stopping a client loses what is not saved**, because the game cannot be told to save from outside. For `main` this needs `--force`.
- A client with `steam=on` needs a running Steam. `main` and such a client can run at the same time, but **start `main` first**: Steam does not start the game while another client uses Steam.
- `args` of a client are more options for the game, such as `args="-debug"`.

### Terms of service
Every new client shows the game's terms of service. Automated tests may only accept them for you if you say so yourself:

```bash
pz-dev eula                                # asks you
pz-dev eula agree | disagree
```

Your answer is kept with date and time in `~/.config/pz-dev/eula.json`. Agreeing works only in a terminal. It counts for the version of the terms in your game: when the game brings new terms, pz-dev needs a new answer. If Steam did not install the game and there is no client yet, add `--program FOLDER`. Without it, a person has to click in each new client. It never applies to `main`.

## Mods
Without `-i` a command is for `main`. `-i` can be given several times.

```bash
pz-dev mods list -i test1
pz-dev mods install MyMod -i test1         # for a test
pz-dev mods install MyMod --publish        # for the game's upload screen
pz-dev mods remove MyMod [--publish]

pz-dev mods info MyMod
pz-dev mods get MyMod workshop.tags
pz-dev mods set MyMod workshop.tags "Build 42;Items"
pz-dev mods get MyMod mod.poster > poster.png
pz-dev mods set MyMod workshop.preview < preview.png
```

- In a client other than `main`, test mods win over the same mod from the Workshop. In `main` the game prefers the Workshop copies.
- `--publish` does not upload anything. It refuses what the game would refuse, unless you give `--force`.
- An installed `workshop.txt` that differs is kept, because the game writes the Workshop ID to it. `--text` replaces it.

## Servers
Only for mods that you want to test on a server. This needs the game's dedicated server, which is "Project Zomboid Dedicated Server" in Steam. The commands for clients work for servers too.

```bash
pz-dev create server srv1 steam=off        # uses the one that Steam installed, or program=FOLDER
pz-dev edit srv1 port=16300 ini.PVP=false sandbox.ZombieLore.Speed=2
pz-dev edit srv1 sandbox=my_SandboxVars.lua  # copy a whole file
pz-dev start srv1
pz-dev send srv1 players
pz-dev stop srv1
pz-dev start srv1 --new-world              # without this it goes on with the old world
pz-dev kill srv1                           # like a crash: nothing is saved

pz-dev mods install MyMod -i srv1 -i test1
pz-dev mods add 3863207125 -i srv1         # the server downloads this Workshop item
pz-dev mods enable | disable | order MyMod -i srv1
```

- Stop a server before changing its mods.
- The first start makes a password for the user `admin` and keeps it in the file `admin-password` of the instance.
- The UDP port is `port` plus 1. Single sandbox options can be changed after the first start or after `sandbox=FILE`.
- `--new-world` deletes the world without asking. Settings, mods and accounts stay.
- For tests that hook into the server's Java code, `start` also takes `--classpath PATH`, `--main CLASS` and `-D KEY=VALUE`. They count for that start only.

## Locks
A lock keeps scripts and people out of each other's way:

```bash
pz-dev lock srv1 "nightly test"
pz-dev start srv1 --as "nightly test"
pz-dev unlock srv1 --as "nightly test"     # or --force, if nobody uses it any more
```

While an instance (a client or a server) is locked, every command that changes it needs the label. Showing its list, settings, mods and log does not. A running instance that nobody locked cannot be locked, because somebody may be using it.

## Tests
```bash
cd tests && python3 -m unittest test_mods test_instances test_eula
```

## Licence
MIT, see [LICENSE](LICENSE).
