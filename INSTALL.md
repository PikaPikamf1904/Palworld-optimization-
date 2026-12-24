# Install, update, uninstall

This is a test package. It has not been released, and it has only been used for a few short recordings on one Windows laptop. Nobody has run it on a Steam Machine yet.

## Windows 10 or 11

Python and PresentMon are included. Nothing else is needed.

1. Right-click the `.zip` > **Properties** > tick **Unblock** if it is there > OK. Otherwise Windows warns about every file.
2. Right-click the `.zip` > **Extract All**. A folder such as `Documents\palkit` is fine.
3. Double-click `Start-Here.cmd` and choose **1. Diagnose my game**. Windows asks for permission and a new window goes on. Then play as usual; there is nothing to press. Afterwards the menu is shown again.

Recording frames needs administrator rights, and Windows asks for them when you choose **Diagnose my game** or a benchmark. To avoid being asked, add your account to the "Performance Log Users" group and sign in again.

**Administrator rights:** if Windows asks for the password of a *different* account, do not enter it. palkit would then look at that person's game settings, not yours. Use the group above instead. palkit's check stops you if this happens.

- If Windows asks for **another person's password**, use that group instead. Otherwise the kit runs as the other person and cannot find your game settings.
- On a Windows that is not in English, frame times work but CPU, GPU and memory data may be missing. The kit says so.

## SteamOS and Linux

Needs Python 3.9 or newer and MangoHud. SteamOS should have both; `check` tells you.

1. In Desktop Mode, copy the `.tar.gz` to your home folder and open Konsole there.
2. `tar xf palkit-*-linux.tar.gz && cd palkit-*/`
3. `./palkit.sh steamos`, then paste the line it prints into Steam > Palworld > Properties > Launch options.
4. `./palkit.sh check`
5. `./palkit.sh`, then choose **Diagnose my game**

Nothing is installed in the system, so SteamOS updates do not affect it. If you move the folder later, repeat step 3: the line holds the folder's path.

## Check the download

`sha256sum -c SHA256SUMS` on Linux. On Windows compare `Get-FileHash file.zip` with the line in `SHA256SUMS`.

## Update

1. Choose **Restore original settings**, or run `palkit restore`. If you installed the module mod, run `palkit modules uninstall` too.
2. Extract the new version into a new folder.
3. Move `results`, `save-backups` and `my-settings` (your own profiles and AutoTune's state) across if you want to keep them.

**From 0.5.0 to 0.5.1:** the text menu is back as the normal start, a diagnosis takes five minutes, and reports are plain text. Nothing else changes; your recordings, plan and profiles still work.

**From 0.4 to 0.5:** the profile `low-end` is now `potato`, and `experiment-textures` is now `experimental`. The old names still work in commands, and a profile that 0.4 applied can be undone by 0.5. Old recordings still open.

## Uninstall

1. Close Palworld.
2. Windows: open a terminal in the folder and run `.\palkit uninstall`. Linux: `./palkit.sh uninstall`.
3. On Linux, clear Palworld's launch options in Steam.
4. Move `save-backups` and `my-settings` out if you want to keep it, then delete the folder.

## What it changes outside its folder

| Place | What | Undone by |
|---|---|---|
| Palworld's `Engine.ini` | The settings of the profile you apply | `remove` or `uninstall` |
| The same folder | `palkit-state.json` while a profile is applied, and `Engine.ini.palkit-backup` | Both go with `remove` if the file could be put back exactly. If the game rewrote it, the backup stays and `remove` says where. An older backup is never overwritten: it gets a number, such as `Engine.ini.palkit-backup-1`. |
| The game's `Mods` folder | The folder `PalkitRuntime`, only if you install the module mod. palkit never installs the mod loader it needs (UE4SS). | `modules uninstall` or `uninstall`. Files you changed yourself stay, and palkit names them. |

| `SaveGames` | Only `palkit saves restore`, after you confirmed it: a copy goes in, and the present saves are renamed, not deleted | Rename the folder back |

It never writes to the game's own files, and never sends anything to the internet. `palkit server` talks only to the server address you give it, and sends that server its admin password.

A `session` also keeps a copy of your `Engine.ini` from before the test, as `Engine.ini.before` in the results folder.

## Restore a save copy

1. Close Palworld and turn off Steam Cloud for it. If you play on another PC too, copy its `SaveGames` folder first: its worlds may be newer.
2. `palkit saves list` shows the copies. `palkit saves check NAME` checks one against the list of files made with it.
3. `palkit saves restore NAME`. It asks you to confirm, refuses while the game runs, and checks the copy again. Your present saves are not deleted: their folder is renamed to `SaveGames.before-restore-` and the date.
4. Start the game and check the world, then turn Steam Cloud on. If Steam reports a conflict, the local files are the copy you just restored, and the cloud files are the ones from before. Choose local only if you are sure you want the restored copy everywhere.
