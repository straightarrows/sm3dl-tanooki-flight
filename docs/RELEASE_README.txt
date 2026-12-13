Super Mario 3D Land - Tanooki Flight  v1.0
==========================================

SMB3-style flight for Tanooki Mario. Dash until the P-meter is full, jump, and tap A or B to keep
climbing for about 4 seconds. Runs on a real 3DS (Luma3DS) and in the PC recompilation.

This download has no Nintendo data. The patcher builds the mod from your own decrypted ROM.


What it does
------------
- P-meter: dash as Tanooki, Statue Tanooki or White Tanooki to fill it (about 2 seconds). A P-meter
  shows on screen and the P-meter sound plays while it is full.
- Flight: jump with a full meter, then tap A or B for lift. The flight lasts 4.25 seconds, like
  SMB3. Landing early keeps the time you have left as meter.
- A flying pose (legs tucked back) instead of the slow-fall kick.
- The camera follows you up, even above a level's normal camera zones and height limits.
- Scenery and enemies stay visible while you fly over them.
- Levels are adjusted so flying doesn't break them: death planes in Bowser castles, and in
  autoscroll levels the screen edge pushes you along instead of killing you. Flying over the top
  of the screen is safe, as in SMB3.
- A speaker icon on the pause menu (bottom screen, left of Mario's head) turns the P-meter
  sound on and off.


What you need
-------------
- Your own decrypted Super Mario 3D Land ROM as .3ds, .cci or .cxi:
    European (CTR-P-AREP)          3DS and PC
    USA (CTR-P-AREE, revision 1)   3DS only, experimental (see Known issues)
- Python 3.10 or newer: https://www.python.org/downloads/
  (On Windows, tick "Add python.exe to PATH" during install.)
- For 3DS: a console with Luma3DS.


Patching for 3DS
----------------
1. Double-click "Tanooki Flight Patcher.cmd" (or run: python tools/sm3dl_patcher_gui.py).
2. Pick your ROM, choose 3DS, pick an empty output folder and press Patch.
3. Copy the "luma" folder from the output folder to the root of your SD card.
4. Hold SELECT while turning the 3DS on, tick "Enable game patching", save.
5. Start the game from the HOME Menu as usual (the cartridge or the installed copy).

Command line instead of the window:
    python tools/sm3dl_patcher.py YourRom.3ds --target 3ds --out SD

To remove the mod, delete luma/titles/0004000000053F00 (EUR) or
luma/titles/0004000000054000 (USA) from the SD card.

Azahar: copy the contents of luma/titles/<title id>/ to the emulator's
load/mods/<title id>/ folder.


PC
--
The mod is built into the Tanooki flight fork of the PC recompilation (European ROM only):
    https://github.com/straightarrows/sm3dl-tanooki-flight  (branch tanooki-flight)
Build it the same way as the original recomp:
    build.cmd -Portable -Cartridge "YourRom.3ds" -Language en
The build runs this patcher for you. Set SM3DL_FLIGHT=0 before starting the game to play
without flight.


Known issues
------------
- USA: the patcher supports the USA game (revision 1), but the USA version has not been
  played yet. Please report how it goes.
- PC: occasional short freezes and some graphical glitches on some PCs. These also happen with
  flight off, so they come from the PC renderer, not this mod.
- Rare brief blue flash while flying high (seen on PC).
- The 60 FPS patch for 3DS is a separate code patch and can't be used together with this one.


Credits
-------
- Tanooki flight mod: straightarrows
- Super Mario 3D Land recompiled (the PC port): Okxmir and contributors
  https://github.com/Okxmir/super-mario-3d-land-recompiled
- Super Mario 3D Land is (c) Nintendo. This is an unofficial fan mod; buy the game and dump
  your own copy.
