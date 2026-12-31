# pz-dev

<p align="center">
  <img src="logo.png" alt="The logo of pz-dev: a terminal in front of three game windows" width="240">
</p>

For developing Project Zomboid (Build 42) mods on Linux: runs several clients side by side, installs mods in them, and prepares mods for the Workshop. It can run test servers too.

**Early version.** Tested with game version 42.23.0, including automated tests with two real clients.

Not affiliated with The Indie Stone, the makers of Project Zomboid.

## Install
It needs Python 3.11 or later and the game. **For clients only, you don't need the dedicated server.**

On Fedora 44 and 45, and on AlmaLinux and other relatives of Enterprise Linux 10, there is a package. It brings [`pz-server`](https://github.com/swinzy/pzserver-cli) with it:

```bash
sudo dnf copr enable m1nicrusher/pz-tools
sudo dnf install pz-dev
```

Elsewhere, or without root, use the single file with everything in it from the [releases](https://github.com/swinzy/pzdev-cli/releases):

```bash
curl -fL --create-dirs -o ~/.local/bin/pz-dev https://github.com/swinzy/pzdev-cli/releases/latest/download/pz-dev
chmod +x ~/.local/bin/pz-dev
```

Use one of the two, not both: a file in `~/.local/bin` usually hides the package. To build the file yourself:

```bash
git submodule update --init
python3 build.py                           # makes dist/pz-dev
```

| Variable | Meaning | Default |
|---|---|---|
| `PZDEV_SOURCE` | where a relative mod path starts; `./` and `../` always start at the current folder | the current folder |
| `PZDEV_HOME` | where the clients and servers are kept | `~/.local/share/pz-dev` |
| `PZDEV_ZOMBOID` | data folder of the real client | `~/Zomboid` |
| `PZDEV_CLIENT`, `PZDEV_SERVER` | folder of the game or the dedicated server for new instances | the one that Steam installed |
| `PZDEV_PORT` | first port for new servers; the next ones go up in steps of 10 | 16261 |
| `PZDEV_CLICK` | command that clicks into a client's window, see [Tests](#tests-in-the-game) | none, you click |
| `PZDEV_KEYS` | command that presses the keys in its arguments in a client's window, see [Tests](#tests-in-the-game) | none; set with `--container` |
| `PZDEV_PICTURE` | command that saves a picture of a client's window to the file in its argument, for tests that did not pass | the game's own screenshot |
| `PZDEV_RENDER_NODE` | graphics card for [tests without a screen](#without-a-screen), or `none` | the first one that works |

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

- **Stopping a client loses what is not saved**, because the game cannot be told to save from outside. Only a client that joined through the [bridge](#tests-in-the-game) saves first. For `main` this needs `--force`.
- A client with `steam=on` needs a running Steam. `main` and such a client can run at the same time, but **start `main` first**: Steam does not start the game while another client uses Steam.
- `args` of a client are more options for the game, such as `args="-debug"`.

### Terms of service
Every new client shows the game's terms of service. Automated tests may only accept them for you if you say so yourself:

```bash
pz-dev eula                                # asks you
pz-dev eula agree | disagree
```

Your answer is kept with date and time in `~/.config/pz-dev/eula.json`. Agreeing works only in a terminal. It counts for the version of the terms in your game: when the game brings new terms, pz-dev needs a new answer. If Steam did not install the game and there is no client yet, add `--program FOLDER`. Without it, a person has to click in each new client. It never applies to `main`.

### How many run at once
```bash
pz-dev limits                              # what runs and who waits
pz-dev limits servers=5 clients=4          # for all instances of this user on this machine; off: no limit
pz-dev start test1 --wait 30               # wait for 30 minutes at most
```

Without a setting there is no limit. When it is reached, `start` and `test` wait in order of arrival and show their place. A test gets the slots for its server and all its clients together. Only a client that joins a running server (`--join`) does not queue behind the others, but takes the next free slot. A slot is free as soon as the game has ended, and a place in the queue as soon as its `pz-dev` has ended. `main` does not count, nor does a game that `pz-dev` did not start.

To share the limit between containers, give them the same `~/.config/pz-dev` and `~/.local/state/pz-dev`.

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
- Servers with `steam=on` and Workshop items that share one program folder start one after another, because two downloads at once break each other. This does not cover an item that is updated while another server is already running.
- The first start makes a password for the user `admin` and keeps it in the file `admin-password` of the instance.
- The UDP port is `port` plus 1. Single sandbox options can be changed after the first start or after `sandbox=FILE`.
- `--new-world` deletes the world without asking. Settings, mods and accounts stay.
- For tests that hook into the server's Java code, `start` also takes `--classpath PATH`, `--main CLASS` and `-D KEY=VALUE`. They count for that start only.

## Tests in the game
A test file is Lua. `pz-dev` starts a temporary server and clients without Steam, lets the clients join, runs the steps in order and reports each one. This needs the dedicated server.

```lua
return {
  clients = 2,             -- 0 to 8, default 1
  mods = { "../MyMod" },   -- paths; ./ and ../ start at the folder of this file
  steps = {
    { on = "server", name = "start fire",
      run = function(t) return { x = 10 } end },
    { on = "client1", name = "sees fire", timeout = 20,
      wait = function(t) local p = getPlayer() return p and p:getX() > 10 end,
      check = function(t) t.equal(t.results["start fire"].x, 10) end },
  },
}
```

```bash
pz-dev test fire.lua [more.lua ...] [--json]
pz-dev test fire.lua --keep --as "my name"  # keep the instances; list shows for whom and since when
```

- `clients` and `mods` have to be plain values, because `pz-dev` reads them before the game runs. List the mods that yours requires too.
- `run` and `check` are called once, `wait` again and again until it returns something true, for `timeout` seconds (default 30). A step needs at least one of them. An error in `wait` ends the step, so it has to cope with things that are not there yet.
- Instead of functions, a step on a client can have `action = "stop"`, which quits in the normal way and saves, or `action = "start"`, which starts the client and waits until it is in the game (`timeout` is 300 there). A client whose first step is `action = "start"` does not start with the others:

  ```lua
  { on = "client2", name = "leaves", action = "stop" },
  { on = "client2", name = "comes back", action = "start" },
  ```
- `action = "keys"` presses keys in a client. This works only [without a screen](#without-a-screen), because on an ordinary desktop they could reach another window:

  ```lua
  { on = "client1", name = "shift and e", action = "keys", keys = "down:Shift wait:0.1 down:e wait:0.15 up:e up:Shift" },
  ```

  `key:e` is a short press; where timing matters, use `down:`, `wait:` (seconds) and `up:`. Every key has to go up in the same step. Keys are those of a US keyboard: single characters without Shift, `Shift`, `Ctrl`, `Alt`, `Tab`, `Return`, `Escape`, `Space`, `BackSpace`, `Delete`, `Up`, `Down`, `Left`, `Right` and `F1` to `F12`.
- What `check` returns, or `run` without a `check`, is in `t.results` for later steps: numbers, text, booleans and tables of these. Each step loads the file again, so local variables at its top do not last. `t.data` is a table for the functions of one step.
- Checks: `t.equal(actual, expected)`, `t.near(actual, expected, distance)`, `t.ok(value)` and `t.fail(text)`, each with an optional text at the end.
- Exceptions in the game's Java code do not reach Lua. `pz-dev` finds them in the log and shows them with the step, which can still pass. With `exceptions = "fail"` in a step, it fails if there was one in any instance since the step before.
- After a step that did not pass, the rest is skipped and the instances are kept, with pictures of the clients. Otherwise they are deleted, unless you give `--keep`. Kept ones are stopped, take only disk space, and stay until you delete them. For many tests in the same world, make instances of your own with `create`: `pz-dev` never deletes those.
- The server gets 4 GB of memory; `--memory 8g` gives it more.
- Exit code: 0 passed, 1 a step did not pass, 2 the test could not be run.
- The game wants a real click before a client begins. Click into its window when `pz-dev` says so, or set `PZDEV_CLICK` to a command that does it. It is called every 1.5 seconds until the client is in the game, with the client's name in `PZDEV_INSTANCE` and its process ID in `PZDEV_PID`. With several clients on one screen it has to bring the right window to the front first, because a click goes to the window that is there.
- A client that is not in the game 5 minutes after its start ends the test.

### Without a screen
```bash
pz-dev test fire.lua --container
```

This runs the test in a [podman](https://podman.io) container with a virtual desktop: no windows, and nothing to click. The first time it builds an image of about 1 GB from Fedora packages. The game is not in it: the container reads your own copy, and [your answer to the terms](#terms-of-service) counts there too. Kept instances are ordinary ones that you can start outside.

- The container sees only the game, the server, the test files with their mods, and the folders of `pz-dev`. A link in a mod that leads somewhere else does not work.
- `pz-dev` says what draws. Without a graphics card that works it is the processor. That needs many cores: with 16 the game ran at 17 to 19 ticks per second, with 4 at about 2, which is too slow for tests that depend on time.
- Exit codes from 125 come from podman: the container could not be run.

### By hand
The same works with your own instances:

```bash
pz-dev create server srv1 steam=off bridge=on
pz-dev create client test1 steam=off
pz-dev start srv1
pz-dev start test1 --join srv1             # makes the account and the character by itself
pz-dev run test1 'return getPlayer():getX()'
pz-dev stop test1                          # with the bridge a client saves first
```

`bridge=on` puts the game mod `pzdev-bridge` on the server and on clients that join it. **It runs any Lua that `pz-dev` gives it**, so it works only in instances that `pz-dev` started for it, for 24 hours, and never on a server with `Public=true`. It takes nothing from the network, and `main` never gets it.

## Locks
A lock keeps scripts and people out of each other's way:

```bash
pz-dev lock srv1 "nightly test"
pz-dev start srv1 --as "nightly test"
pz-dev unlock srv1 --as "nightly test"     # or --force, if nobody uses it any more
```

While an instance (a client or a server) is locked, every command that changes it needs the label. Showing its list, settings, mods and log does not. A running instance that nobody locked cannot be locked, because somebody may be using it.

## Tests of pz-dev
```bash
cd tests && python3 -m unittest test_mods test_instances test_eula test_bridge test_limits
```

## Licence
MIT, see [LICENSE](LICENSE), except for the logo: see [LICENSE-ARTWORK.md](LICENSE-ARTWORK.md).
