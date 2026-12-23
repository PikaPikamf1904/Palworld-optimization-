# Infinite-ammo diagnosis

For a PC where unmodded Palworld does not use up ammo. Takes about 20 minutes. Stop as soon as a step gives a clear answer.

## What we know (v1.1.1)

The first and third points come from official patch notes. The others come from reading the server program and its settings file; none was seen happening in a running game.

- No official patch note describes this exact bug. Two related ones are fixed: ammo counts out of sync on dedicated servers (v1.0), and the on-screen count stuck at 0 after a reload (v1.0.4). **Update first.**
- The server's default settings file has no ammo option, so a world setting is unlikely.
- Base defenses use no ammo since v1.0. That is intended. The game also has a per-weapon "no bullet needed to reload" flag, so some special or mounted weapons may be free on purpose.
- The magazine count is stored **for each individual gun** in the save. The game also keeps a separate local copy during reloads, and it has internal checks for mismatched or failed gun records.

**Main suspect:** one gun's saved record is damaged. That would explain why only one of two identical laptops is affected. It is not proven; steps 3 and 5 test it.

## Before you start

1. Close Palworld on his laptop.
2. Turn off Steam Cloud for Palworld on **both** laptops (Steam > Palworld > Properties > General).
3. Copy `%LOCALAPPDATA%\Pal\Saved\SaveGames` to a USB drive. Open the copy and check that a world folder in it contains `Level.sav`, with the same size as the original. **Keep this copy untouched.**
4. The steps below change his world a little. When finished, close the game and copy the USB version back if he wants it exactly as it was.
5. Do not drop, repair or dismantle the affected gun. It is the evidence.

## Step 1: compare the two laptops (5 min)

Double-click `Check-PalAmmo.cmd` on both laptops and name them `brother` and `mine`. Put both reports in this folder, then run:

```powershell
powershell -ExecutionPolicy Bypass -File Check-PalAmmo.ps1 -Compare PalAmmo-mine.txt -With PalAmmo-brother.txt
```

Look for a different `steam.buildid` or `exe.sha256`, a changed `config.*` line, or anything under `mods.*`. World details will always differ.

## Step 2: is the ammo really not used? (3 min)

In his world, with the affected gun:

1. Write down the magazine count and the inventory count.
2. Fire 5 shots. Write both down.
3. Reload. Write both down.
4. Put **all** of that ammo in a chest and read the number there. The chest shows the real amount.
5. Quit to the title screen, load again, and read it once more.

| Result | Meaning |
|---|---|
| Screen never changes, chest is lower | Display bug |
| Correct after loading again | Client and world out of sync |
| Magazine drops, but reloading costs nothing | Reload is not taking ammo |
| Nothing ever drops, even after loading again | Ammo is really not used |

## Step 3: is it the gun? (3 min)

1. Craft a **new** gun of the same type and repeat step 2.
2. Repeat with a different gun that uses the same ammo.
3. Repeat with a gun that uses other ammo.

| Result | Meaning |
|---|---|
| New gun works, old one does not | That gun's saved record. **Workaround: use the new gun.** |
| Same ammo fails in every gun | The ammo stack or item |
| Every gun fails | Player, world or installation: go on |

Then take off all accessories and armor and put away every Pal. If that fixes it, add them back one at a time.

## Step 4: is it the world or the PC? (3 min)

On his laptop, create a **new world** and repeat step 2. Working there means the installation is fine and the problem is in his save.

## Step 5: move his world to the identical laptop (5 min)

This is the strongest test, because the hardware matches.

1. Close Palworld on both, and back up your own `SaveGames` folder too.
2. Copy the world folder (the long random name that contains `Level.sav`) from the USB copy into `%LOCALAPPDATA%\Pal\Saved\SaveGames\<your Steam ID>\`.
3. Load it and repeat step 2.

| Result | Meaning |
|---|---|
| Bug appears on your laptop | It is in the save |
| Bug does not appear | It is his installation. Verify game files in Steam and retest. |

Delete only that copied folder when finished, then turn Steam Cloud back on for both. If Steam reports a conflict, choose the local files.

## Step 6: if you play together

Have him join your world, then join his, repeating step 2 each time. Following the host points to the world. Following him points to his character or client.

## What to send back

- Both `PalAmmo-*.txt` files
- The numbers from steps 2 and 3
- Weapon name, ammo name, and single-player, co-op or dedicated server
- A short video, if possible

## About a fix

None is included, because the cause is not known yet. A wrong fix could take ammo twice. If step 3 finds a bad gun, replacing it is the fix and no mod is needed. If it reproduces in a new world on a clean install, it is a game bug: report it to Pocketpair, and a separate fix module becomes worthwhile.
