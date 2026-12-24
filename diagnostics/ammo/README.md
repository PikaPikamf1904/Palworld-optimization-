# Infinite-ammo diagnosis

For a PC where unmodded Palworld does not use up ammo.

## First: which gun is it? (10 seconds)

**These guns have an endless magazine by design**, so a magazine number that never moves is normal:

- Overheat Rifle
- Beam Launcher
- Marksman Revolver and Core Eject Shotgun (the ULTRAKILL guns)
- the Terraria gun, and the mining laser

If only one of these shows the problem, it is probably not a bug. The Overheat Rifle and Beam Launcher seem to have their own ammo item, so also look at the *carried* number. If an ordinary gun shows it too, go on.

## The 5-minute test

On the PC that **hosts** the world with the bug:

1. Update Palworld in Steam. Related ammo bugs were fixed in v1.0 and v1.0.4.
2. Double-click `Test-PalAmmo.cmd` and do what it says: close the game, fire 10 shots with the affected gun, reload, quit, answer five questions.
3. Send the `AmmoTest-....zip` it makes to the person helping you. **It contains a copy of the world, including player names. Do not post it publicly.**

It only copies saves and checks each copy. It never changes one.

The helper then runs:

```powershell
py -m pip install pyooz
py -m palkit ammo-check AmmoTest-20261225-100000.zip
```

Run it from the kit's folder with an installed Python 3. `pyooz` (GPLv3, not included here) is needed because v1.1.1 saves use Oodle compression.

| Verdict | Meaning | Next |
|---|---|---|
| NORMAL IN THE SAVE | Ammo was used. The screen shows the wrong number. | Check the chest count (step 2 below) |
| BUG CONFIRMED IN THE SAVE | Ammo was really not used | See whether a damaged gun record is listed |
| PARTLY WRONG | Only firing or only reloading fails | Note which, then step 3 |
| UNCLEAR | The reason is given: ammo was picked up, the shots never reached the save, or the gun has an endless magazine | Do what the line says and repeat |

If the report lists a **damaged record** for the affected gun, craft a new gun of the same type and test again. If the new one works, that is the fix. Keep the old gun until then.

## What we know (v1.1.1)

| Finding | Evidence |
|---|---|
| No patch note describes this exact bug. Two related ones are fixed: ammo counts out of sync on dedicated servers, and the on-screen count stuck at 0. | Official patch notes |
| No ammo option exists in the server's default settings, so a world setting is unlikely | Settings file |
| Base defenses use no ammo since v1.0. That is intended. | Patch notes |
| Six weapons are marked with an endless magazine: `OverHeatRifle`, `BeamLauncher`, `OctaviaRevolver`, `OctaviaShotgun`, `YakushimaGun001`, `LaserMiningTool`. The other player guns are not. | Read from the running Windows v1.1.1 server (Runtime, server build). That "Octavia" means the ULTRAKILL guns and "Yakushima" the Terraria ones is my reading of the names. |
| The Overheat Rifle has an ammo item. The Beam Launcher seems to have one too. Whether firing them uses it up was not checked. | Patch notes for the first, a player guide for the second |
| Each gun has its own save record holding its loaded rounds | Read from a save written by v1.1.1 |
| The server loads a damaged gun record, keeps it, and writes no warning | Tested once by hand for this project: 8 of 9 deliberately damaged records survived a load and save. Synthetic damage, nobody online. |

**Main suspect:** one gun's record is damaged. It would stay damaged forever, and only that world would be affected, which fits one of two identical laptops. **It is not proven**: nobody has seen such a record cause free ammo. The test above checks exactly this.

## If more is needed

Before these steps:

1. Turn off Steam Cloud for Palworld on both laptops (Steam > Palworld > Properties > General).
2. Close the game and copy the saves: `.\palkit backup-saves`, or copy `%LOCALAPPDATA%\Pal\Saved\SaveGames` to a USB drive.
3. Do not drop, repair or dismantle the affected gun. It is the evidence.

### Step 1: compare the two laptops

Double-click `Check-PalAmmo.cmd` on both laptops and name them `brother` and `mine`. Put both reports in this folder, then run:

```powershell
powershell -ExecutionPolicy Bypass -File Check-PalAmmo.ps1 -Compare PalAmmo-mine.txt -With PalAmmo-brother.txt
```

Look for a different `steam.buildid` or `exe.sha256`, a changed `config.*` line, or anything under `mods.*`. World details will always differ.

### Step 2: is the ammo really not used? (3 min)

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

### Step 3: is it the gun? (3 min)

1. Craft a **new** gun of the same type and repeat step 2.
2. Repeat with a different gun that uses the same ammo.
3. Repeat with a gun that uses other ammo.

| Result | Meaning |
|---|---|
| New gun works, old one does not | That gun's saved record. **Workaround: use the new gun.** |
| Same ammo fails in every gun | The ammo stack or item |
| Every gun fails | Player, world or installation: go on |

Then take off all accessories and armor and put away every Pal. If that fixes it, add them back one at a time.

### Step 4: is it the world or the PC? (3 min)

On his laptop, create a **new world** and repeat step 2. Working there means the installation is fine and the problem is in his save.

### Step 5: move his world to the identical laptop (5 min)

This is the strongest test, because the hardware matches.

1. Close Palworld on both, and back up your own `SaveGames` folder too.
2. Copy the world folder (the long random name that contains `Level.sav`) from the copy of his saves into `%LOCALAPPDATA%\Pal\Saved\SaveGames\<your Steam ID>\`.
3. Load it and repeat step 2.

| Result | Meaning |
|---|---|
| Bug appears on your laptop | It is in the save |
| Bug does not appear | It is his installation. Verify game files in Steam and retest. |

Delete only that copied folder when finished, then turn Steam Cloud back on for both. If Steam reports a conflict, choose the PC where you played last. "Local files" means the PC you are sitting at.

### Step 6: if you play together

Have him join your world, then join his, repeating step 2 each time. Following the host points to the world. Following him points to his character or client.

## About a fix

None is included, because the cause is not established. A wrong fix could take ammo twice. Replacing a damaged gun needs no mod. If the bug also appears in a new world on a clean installation, it is a game bug: report it to Pocketpair, and a separate fix module becomes worthwhile.
