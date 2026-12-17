# SM3DL (EUR, CTR-P-AREP) Tanooki flight notes

All addresses are guest addresses (code.bin is loaded at 0x100000).

## Tanooki float = player action "FallSlowly"
- Vtable pointer stored in the object: **0x3d10f4** (ctor 0x1b9048 writes it from literal 0x1b907c). Slots: +12 0x2592e0, +16 **0x1b8ef0 update**, +20 **0x1b8e5c start**, +24 0x258b1c, +28 0x1b8c20 (re-orients velocity to gravity). (Earlier notes said "vtable 0x3d1100"; that is the +12 slot, so comparing [state] with 0x3d1100 never matched.)
- `state` (r0 / r4) fields:
  - +4: player holder. [holder+0] = actor, [holder+16] = input object, [holder+20] = gravity source
  - +76: set on start from const field 168
  - +88: sub-object (animation or effect control)
  - +92: current slow-fall speed, ramped by +const[160] each frame up to const[16]*const[156]
- Actor fields: **+36 velocity (vec3)**, +108 gravity axis (vec3; the sign still has to be checked at runtime), +12 front direction
- What update 0x1b8ef0 does each frame: it splits the velocity into its gravity-axis part and multiplies that part by const[164] (0.25 for Mario). It ramps +92 toward the cap. Then it calls 0x258cd8, the shared air control.
- Hook point for flight: **0x1b903c** (end of the update; r4 = state, so the velocity can be overwritten here).

## Player constants table
- Accessor 0x26e1dc returns the runtime object. Its vtable 0x3caab4 (Mario) or 0x3cc4b4 is made of getters, and the getter at vtable offset X returns field X of the table.
- **Table data: 0x3efae4 in .data (writable).** Mario values:
  - 16: 3.8 (fall speed cap)
  - 156: 0.2 (slow-fall multiplier, so the cap is 0.76 per frame)
  - 160: 0.01 (ramp per frame)
  - 164: 0.25 (vertical damping)
  - 168: 0.5
  - 192: 0.5
- Some Luigi overrides live at 0x3efee4.

## Run / dash (P-meter source)
- Move animation blend controller update: 0x1bb1c4. `[obj+20]` holds the current ground move animation: 0 Walk, 1 Run, 2 Dash, 3 SuperStarDash, 4 DashStart (switch at 0x1bafb0).
- Hook point for the P-meter: 0x1bb300 (r4 = obj, after +20 is updated).

## Hooking
- tools/prepare_recompiler.py injects C before an instruction (`if insn.addr == 0x... { writeln!(out, ...) }`).
- Native code includes recomp.h: rd32/wr32, get_f32/set_f32, recomp_mem.

## Power-up (player mode)
- `[[holder+64]]` (holder = the player-info object, `[actor-owner+116]` elsewhere) = mode.
- Order follows the model table at 0x3b94c4: 0 Super, 1 Small, 2 Fire, **3 Tanooki**, 4 Boomerang, **5 Statue Tanooki**, **6 White Tanooki** (0x308ab8 plays SuperTanookiBlink on 6, 0x2cf184 is "is Tanooki" == 3).
- Still to confirm at runtime that the FallSlowly holder is the same object (the mod logs "power-up N" with SM3DL_FLIGHT_LOG=1).

## Air control 0x258cd8 (also entry 0x258cd4)
- Shared by 5 air states (callers 0x173aac, 0x197e9c, 0x19db84, 0x1b7898, 0x1b8fb8 = FallSlowly). r0/r4 = state, same layout (+4 holder).
- Epilogues at 0x259134 and 0x259164 (`add sp, sp, #108`): the flight hook runs there.

## Flight mod (src/mod_flight.cpp)
- Hooks: 0x1bb300 -> sm3dl_flight_ground(r4), 0x259134/0x259164 -> sm3dl_flight_air(r4).
- P-meter fills over 1 s of dash (move kind 2 or 4), drains in 0.5 s. Jumping with a full meter as a Tanooki opens a 4.25 s window; each A/B tap gives 0.22 s of lift at 0.8x the measured takeoff speed.
- Env: SM3DL_FLIGHT=0, SM3DL_FLIGHT_LOG=1, SM3DL_FLIGHT_ANY_FORM=1.

## Camera
- Camera director update **0x277694**. 0x265e80 returns the active camera poser, and 0x265d44 fills a camera struct on the stack (init 0x265d98): +52 pos, +64 target, +76 up (Y-up). 0x158d70 adjusts it.
- At **0x277734** the struct is copied to `[r4+8]` and run through the modifiers (0x193ce0, 0x194830, 0x140410, 0x159cbc). It is then copied to the render camera `[r4+4]`, which gets its up vector from 0x265c50.
- **The mod does not touch the camera.** Every camera change (distance lock, lift, tilt hook at 0x277734, CameraArea hook at 0x180a1c) was reverted at the user's request.
- Exception, asked for by the user (2026-12-12): in flight only, the active poser's LimitBoxMax.Y (camera ceiling from CameraParam.byml; 86 stages have one) is raised and restored on landing (camera_cap_update in src/mod_flight.cpp, SM3DL_FLIGHT_CAMERA_CAP=0 turns it off). Also in flight: CameraAreaActor update 0x180a10, at 0x180a28 `mov r4, r0` (r0 = area found by 0x26dd74, [r5] = current area): when Mario is above every CameraArea box (found = 0) the current area is kept (sm3dl_flight_camera_area), so the game does not fall back to its static default camera. That was the World 1 castle bug: its areas have no LimitBoxMax.Y, Mario flew out of their tops. Same env switch. Active poser 0x265e80(); limit boxes: Parallel vtable 0x3ce5a0 min +108 max +120 (loader 0x18c2d8), ParallelTarget 0x3d0e08 +100/+112 (0x1b678c), Tower 0x3ccfb8 +100/+112 (0x17a250).
- Actor clipping: per actor via 0x27fd10 (radius) and 0x1dbfa0 (near clip), director at `[[0x277250()]+36]+8`, lists at +8/+12/+16/+20. Camera VisionParam (0x17a3dc): Fovy, Near/FarClip.

## Culling while flying
- **ViewCtrlArea** (StageData boxes, Arg0 = ViewId; 1-1 has 66 boxes and 384 objects with a ViewId). An object with a ViewId is shown only while the player is inside a box whose Arg0 matches. The boxes are thin (scale_y 0.5-6) and sit at floor level, so flying above them hid scenery.
  - Manager: create 0x1c2bc8 (group "ViewCtrlArea" in [obj+0]), ctor 0x1c2bf0 (+8 count, +12 entries {id, on +4, prev +5}, +16 freeze byte). Register 0x1c2a38.
  - Per-frame update 0x1c2ae0: clears every on-flag (skipped if [mgr+16] != 0), then for each area 0x26f404(group, i) calls **0x1d7ae0** (0x250a7c = player position, then area vtable +12 = contains) and sets on for id 0x267c1c(area).
- **Actor clip judge 0x1d4034** -> 0x3313f8(view, pos, s0 radius, s1 near clip, r2 far flag) -> 0x33013c frustum test. Far test is depth > far + radius with far = [view+88] (only when the info's +20 flag is set).
- Frustum test 0x33013c (view = [holder]): rel = pos - eye (eye at view+36), depth = dot(view+24, rel). Hidden if near - radius > depth; if far > -1 and far + radius < depth; if |dot(view+12, rel)| > [+56]*depth + [+60]*radius; or if |dot(view+0, rel)| > [+48]*depth + [+52]*radius. Returns 1 if visible. 0x3313f8 calls it with far = [view+88] only when r2 is set, else far = -1 (no far test). The clip judge clears r2 itself when [[info+24]] == 1.
- "Aloft" = from a flight takeoff until the ground hook runs again (or no player hook for 0.5 s: level change, death).
- Mod patches while aloft:
  - 0x1c2b04 forces the count to 0, so the clear is skipped and ViewCtrl flags latch until landing.
  - 0x1d7aec and 0x26d3d0 hand area tests the position dropped back to takeoff height on even air frames and the real position on odd ones (scratch 0x472f00), so boxes at either height are found.
  - 0x26d458 (`cmp r0, #0` after the KeepOn box test, r8 = box): a box that held the player earlier in this flight still counts as holding him, so its switch stays on until landing (list of up to 256 boxes, cleared at takeoff).
  - 0x1d4068 sets r2 = 0 (no far / draw-distance test) and changes s0: radius >= 2000 -> 1e7 (never culled), else radius + climb.
  - (build 10) The area-test position now sweeps from the real height down to 1000 below takeoff in 250 steps, one per frame (was: alternate real / takeoff height). Boxes on floors above the takeoff height but below Mario were missed before; 1-1's CoinRailMove (ViewId 70) and KuriboTail (ViewId 20/15) hang off such boxes.
  - (build 10, reverted in build 11) Fog: kept the last FogArea while aloft (hooks 0x1bdb58 / 0x1bdb68). It did not bring back the sea, so it was removed. 1-1 FogParam for reference: default exp-square MinDepth 2000 / MaxDepth 28035; FogArea 1 (pos y -11650, scale 25) MaxDepth 330756.
  - (build 11) Clip override at 0x1d406c: after the frustum test, r0 != 0 means clipped. The judge then hides the actor via vtable +40 if [actor+85] (clipped flag) == 0; with r0 == 0 and +85 != 0 it shows it via +44. While aloft with climb > 0, an actor whose depth along view+24 is > -radius is forced to r0 = 0. Reason: 1-1's high-platform coins (ViewId -1, radius 60: column at 7900 y 1150-1450 z -13425; 8150/8325 y 1300-1450 z -11900; arc x 6800-7600 y ~1000-1245 z -9075) were still frustum-clipped in front of the camera (depth ~1000-3300) even with radius + climb.
  - (build 12) Build 11's override (everything with depth > -radius) unclipped ~100 actors per frame and cost a lot of performance. It now applies only inside the frustum widened CLIP_WIDEN (2x) on both axes, using the same slopes [view+48..60] and radius + climb.
  - All are small value patches and could be ported to a 3DS code patch.
  - Airborne test is frame-based (ground-hook call counter, AIR_HOLD 0.5 s), not only the 80 ms clock: after the HUD/sound, long frames made the air hook see a new jump mid-air, re-take off and reset takeoff_height (climb 0 -> far test and culling back). A re-takeoff while aloft also keeps the first takeoff height and latched boxes.
- Projection far plane is not the issue: CameraParam VisionParam FarClipDistance is 88000 in 1-1.
- **SwitchKeepOnArea** update 0x26d3c8(manager, pos = [player+20]+4): for each box, skip it if a box already on this frame shares its switch (0x1c8108); else box vtable +12 contains -> at 0x26d458 `cmp r0, #0` -> 0x26fa7c switch on and append to [mgr+4], else 0x2788b8 off (0x26d488). SwitchOnArea 0x26d350 (one-shot) is left alone.
- 1-1 (FirstStageMap1.szs) KeepOn switches: 15 -> FirstMiddleViewShallow (boxes l_id 46, 47, 64, 66); 87 -> FirstMiddleViewA and 5 FirstCastleFlag (box 37 only); 44 -> CoinRailMove; 30, 85, 66, 80 -> SwitchA/SwitchB visuals on FirstWallA, FirstStepC, FirstRedLattice, FirstStepASideView. SkyLayerCloud has no switch. Coins use ViewIds -1, 3, 5, 70, 80, 95.
- (build 12) Stage-wide SwitchKeepOnArea call is 0x18b540 (`blne 0x26d3c8`, r1 = sp): the position is a **stack copy** of 0x27a5cc, so the pointer check `pos == [player+20]+4` never matched and no KeepOn box was swept or latched in builds 9-11 (log: always "0 boxes kept"). is_player_pos now also accepts a vector equal to the player position. Other callers (0x1348e4 etc.) pass an actor's own position from 0x28028c. Build 11 log: the sea vanished near the top (Mario y ~2600, camera eye y ~3470 around x 4700 z -9200), consistent with leaving switch 15's tall box 46/47 (y -3150, scale_y 5.6).
- Clamped position lives at 0x472f00 (spare space after .bss end 0x472058) rather than on the stack.
- Player position as the game reads it: [[0x3e23c4]+92] = player, [player+20]+4 = position. The air state's "actor" +24 is NOT the position.
- **CameraArea**: camera director 0x277694 calls 0x180a10 at 0x2776a4; it passes the player position (0x27a5cc) to 0x26dd74("CameraArea", pos), which returns the best area containing it. Boxes are floor-level (1-1: 48 areas, scale_y 0.4-12). Hooked at 0x180a28 while aloft (see Camera above).
- Debug clip log hook at 0x1d406c (`cmp r0, #0` after the frustum test) prints actors hidden or shown while aloft, with radius, near, depth in the view and position. The first flight also logs the view's far distance.
- Build 8 clip log: large actors were never clipped (so the water was not the clip judge); radius-60 actors (likely coins) clipped at 800-3000 above takeoff, probably the far test.
- Build 7 clip log (1-1, high flight): the only large actors hidden were radius 2500-6000 (names unreadable via [actor+4]). Likely the water/backdrop planes, whose bounding spheres are too small for their flat shapes. The radius hook now returns 1e7 for radius >= 2000 while flying above takeoff, so they are never culled in flight.
- Sea under 1-1 (still open after build 11): not the clip judge (FirstMiddleViewShallow, FixMapParts, MiddleWater materials, clip radius 30000, never in the clip log) and not fog. SkyLayerCloud (class Sky, vtable 0x3d1de4, clipping invalidated) is the other candidate. Switch 15 KeepOn boxes (l_id, pos, scale): 46 8825 -3150 -14625 (19.8 5.6 15.2); 47 13400 -3150 -50 (same scale); 64 2175 -275 -5625 (2.7 3 2.9); 66 -7125 -7075 -11575 (16.1 10 12.2). Build 11 logs "keep box ... on/off" and an "aloft:" status line (climb, Mario, eye, boxes kept) every 30 air frames to find the moment it goes.
- Build 13 (flight slowdown): builds 11/12 still drew too much while aloft because
  the game's far test was simply off (draw distance 2000, so everything in the level
  passed) and clip_radius added the climb to every actor's radius (at climb 3000,
  a +3000 margin on all sides). Build 13: radius is unchanged except BIG_RADIUS
  scenery; sm3dl_flight_clip applies its own far test at far + 2*climb, capped at
  4*far; the override widens 1.1x sideways (plain radius) and 2.2x vertically
  (radius + climb). Build 12 log: 1-1's high coins (radius 60, ~8150 1520 -11900)
  failed only vertically, side y ~1.9-2.0, horizontal mostly < 1.

- ViewId flags are a far-cull exemption, not a hide (decomp 0x1c2ad8 updateViewIdFlags): the clip judge 0x1d4034 sets r2 = 0 (no far test) when the actor's [[info+24]] ViewId flag byte is 1. The in-flight far test in sm3dl_flight_clip ignored that and hid 4-1's sky bonus (UpUpLandStageMap1: every coin, Trampoline4x4M and CloudBonusWideStep has ViewId 50, box ViewCtrlArea l_id 22 at 17150 2200 10650 scale 10, i.e. y 2200..12200) while aloft. Since the trampolines do not run the ground hook and short cloud hops stay inside the air hold, Mario can stay "aloft" there for a long time after a flight. Fix: the clip_far hook stores the game's r2 (g.clip_far_game) and the mod's far test only applies when it was set.
- Area boxes (AreaShapeCube, ShapeModelNo 0) are bottom-anchored: y in [pos.y, pos.y + 1000*scale_y], x/z within +/-500*scale.

- Reserve item (testing, SM3DL_TEST_STOCK=n in Play-FlightDebug.cmd): stock = PlayerRecord+8 (getter 0x2748f4, setter 0x176b5c clamps 0..6; 3 = Super Leaf). The touch button ButtonItemStock (vtable 0x3c9d48, ctor 0x158a08, +60 enabled) keeps its own nerve: after use it sits in NoItem (exe 0x35e734 `bx lr`, shared; r1 = keeper, [r1] = host) and only leaves it via setGot 0x1589e8 (nerve 0x3f10cc), called by the ItemStocker got handler 0x255c78. Writing the record alone does not refill the button, and record + setGot leaves it stuck in Got (it waits for the ItemStocker's fly-in). The test hook calls the full got handler 0x255c78(stocker, item, &pos, 0) from the NoItem exe after 30 frames; stocker = getSceneObj 0x2775c0(18) - 8, its +12 is the button.

- Star coins (testing, SM3DL_TEST_STAR_COINS=n): save slot s16 at +64, capped 0..999, read inline (map unlock check 0x25b754 `ldrsh r0,[r4,#64]` with r4 = the played file's slot; getter 0x26c268, one bl caller 0x137454). Course cost = Course+0x10 CollectCoinNum (0x26ad84). The hook at 0x25b754 adds n once; dist/test_star_coins_given.txt stops repeats.

## Animation extraction (Blender)
- `tools/szs_extract.py` unpacks the Yaz0+NARC .szs archives; `tools/cgfx.py` reads CGFX skeletons, meshes and skeletal anims (all 7 curve key encodings).
- `tools/blender_fallslowly.py [anim] [out.blend]` builds TanookiMario (body + tail bone-parented to Hip) with the anim as actions. Output: `re/anim/TanookiMario_FallSlowly.blend`, 10 frames @60fps, looping.
- `blender_fallslowly.py Flutter` = SMB3-style flutter preview (`re/anim/TanookiMario_Flutter.blend`, 12 frames @60fps): body still mid-stride like the SMB3 raccoon flutter sprite (FLUTTER_LEG: front leg knee forward, back leg kicked back), elbows bent ~90 deg with fists forward (FLUTTER_UPPER_ARM / FLUTTER_FOREARM world directions, minimal-turn hinge), tail flapping about Mario's sideways axis (FLUTTER_TAIL; Tail2 lags for a whip). Bind tail points straight back (tail space = Hip local). The user then hand-posed the legs at frame 3; `blender -b re/anim/TanookiMario_Flutter.blend --python tools/blender_add_sway.py -- 3 48` spreads that frame over a 48-frame body loop with sine swing about Mario's sideways axis (SWAY: arms vs legs opposite, elbows/knees/hands/feet lag, spine/head bob x2), tail flap unchanged (4 flaps per loop). Pre-sway copy: TanookiMario_Flutter_before_sway.blend. Rebuilding with blender_fallslowly.py overwrites the hand edits.
- Flutter was tried in game (2026-12-05: baked with `bake_blend_pose.py --full --frames=48`, added as its own anim, played in place of FallSlowly) and rejected by the user: removed from mod_flight.cpp and build_flight_anim.py; slow falls use the game's own FallSlowly again. The blend and `re/anim/flutter/flutter_pose.json` are kept for reference; `--full`, `blender_add_sway.py` and the per-anim frame count in build_flight_anim.py still work for any future whole-anim edit.
- The skeleton's stored world matrices (bone +0x74) read as zero translation; world is rebuilt from the local TRS chain (euler XYZ) instead.
- Leg bone axes: thigh (Leg1) rz + = forward, - = back; knee (Leg2) rz - bends the shin back; foot rz 90 = flat. Mario faces +Z.

## Flight anim (legs tucked back instead of the flutter kick)
- Pose: `tools/flight_pose.py` (LEG_TUCK, mean + sine sway per slot), shared by the Blender preview (`blender_fallslowly.py Flight`) and the game data.
- Data: `python tools/build_flight_anim.py` adds a "Flight" skeletal anim (FallSlowly copy, leg members replaced with 9-key hermite sines) to MarioAnimation.szs (175 anims) and a "Flight" header reusing FallSlowly's members to MarioRaccoonDogTailAnimation.szs (68). Output goes to `dist/userdata/mods/0004000000053f00/romfs/ObjectData/` (runtime LayeredFS-style whole-file override). New data is appended at the end of the CGFX; pointers are self-relative and wrap at 32 bits, so back-pointers are fine.
- Blender edits: pose in `re/anim/TanookiMario_Flightedit.blend`, then `blender -b re/anim/TanookiMario_Flightedit.blend --python tools/bake_blend_pose.py -- [bones]` (default FootL FootR Spine) writes `re/anim/flight_pose_edit.json` (game-space euler XYZ per frame 0..10; conversion verified 0.000 deg on unposed bones). `build_flight_anim.py` uses it to override those bones' rotation slots with 11-key hermite curves. Delete the json to go back to plain LEG_TUCK.
- `--tail` also bakes the tail skeleton (JointRoot Tail1 Tail2, 4 keys per frame for the propeller spin) into json 'tail'; the tail archive's Flight then gets its own members. Spinning channels wind 2pi per loop; slopes at the seam unwrap it.
- Both variants ship in the same archives: `Flight` from `re/anim/flight_mod_line/flight_pose_edit.json` (Flightedit: feet + spine, traditional SMB3) and `FlightB` from `re/anim/flight_mod_aggressive/flight_pose_edit.json` (Flighteditaggrtessive: + hip/head lean, propeller tail at 2 turns per 10-frame loop). build_flight_anim.py reads both jsons (VARIANTS); after a re-bake, copy the new flight_pose_edit.json into the variant's folder. At each takeoff mod_flight.cpp picks FlightB 1 time in 4 (xorshift, seeded from the clock) and writes the name into the same 8 bytes at 0x472f80. The variant folders' .szs files are the old single-anim builds.
- CGFX DICT is a patricia tree: bit b = name[b>>3] >> (b&7) & 1; descend while child refbit < parent refbit; root refbit 0xffffffff. `tools/cgfx_dict.py` rebuilds every game DICT byte-identically.
- CANM header 0x28: +8 name, +0x10 loop, +0x14 frames, +0x18 member count, +0x1c member DICT. Bone member 0x34: flags, +4 name, +8 type 5, 10 slots at +0xc, flag bit (6+i) = slot i constant. Curve: start, end, 0, 4, nseg, seg ptr. Segment flags 0x8 = hermite, float keys (f, v, in, out).
- FallSlowly start 0x1b8e5c plays its anim by name: r2 = "FallSlowly" (0x1b8edc), SafeString {0x3d9c3c, name} at sp, player = [[state+4]+4], call [vtbl+8](player, sp).
- Hooks: 0x1b8e80 (str r2,[sp,#4]) swaps the name for "Flight" (written at 0x472f80) while the flight window is open. During flight Mario is mostly in the jump/fall states, not FallSlowly, so the switching runs at the end of the shared air control (0x259134/0x259164, r4 = any air state): it calls the player method [vtbl+8](player, SafeString) with "Flight" when the window opens or the air state changes, and with "FallSlowly" (state vptr 0x3d10f4; was wrongly 0x3d1100 until the build after 3-4's barrier fix, so a held-A fall out of flight played "Fall" while falling slowly) or "Fall" (0x2592d4) when it closes. SafeString goes below sp and all registers are restored. The first call logs the method address ("anim: player .. play method .."). `SM3DL_FLIGHT_ANIM=0` turns it off; it is also off if the mod .szs is missing.

## P sound (power-meter buzz)
- `tools/build_p_sound.py` writes `dist/userdata/mods/0004000000053f00/romfs/SoundData/RedPepperSound.bcsar` from re/full's copy and C:\Users\forma\Downloads\power-meter.mp3 (as power-meter.wav, 22050 Hz mono). It finds a seamless loop (~0.53 s, about 4 wobbles of the buzz), encodes it to DSP-ADPCM (8032 bytes), then:
  - appends it as wave 115 of resident warc 7 (file 309). The warc INFO block was full, so it grows by 0x20 and FILE moves down; wave offsets are FILE-relative.
  - adds program 27 to bank 2 (file 125), cloning the 80-byte direct instrument at 9472, plus wave id 115.
  - overwrites the code of the unused sound SePmDashLoopStartBak2 (#1032, seq file 106, 3462..3577) in place with `program 27, note 60 vel 127 for 1 h, end`, and sets its volume byte to 80.
  - repacks the FILE block. The archive grows by about 8 KB.
- Runtime (mod_flight.cpp p_sound_update, from the ground hook 0x1bb300, which now passes ctx, and the air hook): while the P-meter is full or the flight window is open, call al::startSe(player+8, SafeString) 0x27109c once; when that ends, call al::stopSe(player+8, SafeString, 6) 0x273b1c. The name string is at 0x472f90 (22 bytes). The game checks nothing, so we first check that the getter at [[player+8]+8] is `ldr r0,[r0,#48]; bx lr` and that the keeper [player+0x38] is non-null. `SM3DL_P_SOUND=0` turns it off; it is also off if the mod bcsar is missing.
- Fix (after first test): the PlayerActor's keeper at +0x38 is null, so nothing played. Mario's sounds go through his current form's model actor: holder = [player+164], form = [holder+16+4*[holder+44]] (as 0x132c98 / wrapper 0x273b00); iface = form + 8. A form change stops the sound on the old form actor.
- Untested: whether pause silences it. A scene change resets it, since the player/keeper pointer changes.

## P-meter HUD

- Assets come from tools/build_p_meter_hud.py, which writes to dist/userdata/mods/0004000000053f00/romfs:
  - LayoutData/CounterPowerMeterRun.szs is a copy of CounterTimeLimitMini, with RootPane x=-125, PicBase hidden, and the text boxes 160 wide with a 32-byte buffer.
  - PictureFont20 in all 8 Eu Font.szs gets three new glyphs: U+E000 arrow off, U+E001 arrow on and U+E002 P off. 'p' is the existing P-on glyph.
- Hook at 0x132688 (`add sp,sp,#168`, the end of PlayerActor init 0x131abc). r4 holds the player, [sp+180] the ActorInitInfo and [info+4] the LayoutInitInfo.
  1. alloc 0x2932b0(48)
  2. makeLayout 0x27569c(mem, 0x194ab8, "CounterPowerMeterRun"@0x472e00, lytinfo, [sp]=0)
  3. write the vtables 0x3ced30, 0x3ced60 and 0x3ced74
  4. kill (vtbl[2])
- Each frame, from the ground and air hooks:
  - Show with appear (vtbl[1]) and hide with kill (vtbl[2]).
  - Set the text with 0x27bf34(actor, SafeString{0x3d9c3c,"TxtTime"@0x2578ac}, u16 text@0x472e40, 0).
  - 0x27bf34 reallocates each child text box's buffer to fit the string.
- SM3DL_P_METER=0 turns the HUD off.
- build.cmd does not run the asset tools. Run build_p_meter_hud.py (and build_p_sound.py) by hand after a clean dist.

## Flight perf (build 15)
- With the climb no longer reset by mid-air re-takeoffs (frame-based airborne test), the relaxed in-flight culling stayed on for whole flights: draw distance up to 4x, vertical frustum 2.2x plus a vertical margin of the full climb. On the user's AMD iGPU that slowed flight right down (logs: 400-1200 clip overrides per 30 frames).
- Now Config (env-tunable): SM3DL_FLIGHT_CLIP_UP 2.0, SM3DL_FLIGHT_FAR_PER_CLIMB 1.0, SM3DL_FLIGHT_FAR_MAX 2.0 (x far), SM3DL_FLIGHT_CLIMB_MARGIN 500 (cap on the climb added to the vertical clip margin).
- Ruled out: readable() is a bitset lookup; the replaced bcsar is read from a host ifstream kept open; P sound / HUD updates make guest calls only on change.
- PMETER_FILL 1.0 -> 1.5 s.

## P-meter landing + perf measurements (build 16)
- PMETER_FILL 2.0 s. Landing from a flight keeps the unused flight time as meter (time left / FLIGHT_TIME) instead of 0, SMB3-style; running tops it up. No drain for LAND_GRACE 0.3 s after any landing (landing move kinds aren't dash kinds).
- Debug log: "perf:" line once a second = ground hook calls/s (game logic is 30 Hz) and time inside mod hooks. dist\Play-NoFlight.cmd = SM3DL_FLIGHT=0 + log, for A/B.
- Measured on the user's PC (Ryzen 7 6800U, 15 W, Radeon iGPU; vertex shading runs on the CPU, 8 lanes), title demo, 1x: mod on ~15-22 frames/s, mod code off ~16-22, mod code off + original RomFS ~20-22. Mod hooks ~20 ms/s (2%). So the base recomp is near the limit on this laptop; the flight culling's extra draws cost CPU (vertex shading) while aloft.
- At test time the laptop was on battery with the DC power overlay "Best power efficiency" (961cc777-...): heavy throttling.

## Tanooki-only P-meter (build 17)
- Ground hook: when the form is not Tanooki (3/5/6, via power_up_any), the meter is set to 0, so it never fills, the HUD hides and the P sound stops. Takeoff already needed can_fly.
- Play-FlightDebug.cmd no longer sets SM3DL_FLIGHT_ANY_FORM=1 (that was why Super Mario could fly). Set it by hand for testing.

## Jump-only takeoff + stall logging (build 18)
- Takeoff needs a real jump: a jump button (A/B) down on the first air frame, then vup > 0 within JUMP_WINDOW 0.1 s, once per jump, not while already flying. Before, any first air frame with a full meter took off, including running off a ledge: no upward speed to measure, so lift fell back to LIFT_FALLBACK (2.0) and taps only held Mario level, with the Flight anim on.
- Leaf stall (user: a Tanooki leaf from an enemy stalls the game every few seconds until collected), cause unknown. With SM3DL_FLIGHT_LOG=1:
  - "stall: N ms" when game frames are 100 ms - 5 s apart (ground hook)
  - "romfs read: <file> +off, bytes, ms" for reads >= 5 ms or >= 256 KiB (Dump::read_romfs wrapper in prepare_runtime.py ROMFS_TIMED_NEW; "(mod/moved data)" = from a mod file or a file moved for the added entries).

### Build 19: mid-air takeoff after a ledge fall
- Running off a ledge with a full meter is a normal fall (normal anim). The first fresh jump tap in the air (`air_tap`: tapped, not inside the jump window) then takes off like a jump would, but with no jump speed to measure it skips measuring and uses `last_lift`: the last measured lift (jump vup x 0.8, ~28 from logs), else LIFT_DEFAULT 28. That tap lifts at once. Log: "takeoff mid-air".

### Build 20: binds reset P (goal pole, pipes, warps)
- Hook at rp::startBindPlayer entry 0x2786ac (push {r4,r5,r6,lr}): ground/air hooks don't run while bound, so the P sound kept looping on the goal pole. sm3dl_flight_bind: caller = lr-4; unless it is a bounce/climb (Trampoline 0x127350, BlockNoteSuper 0x147278, BlockNote 0x147ddc, TreeClimb 0x1772a4, Pole rope 0x2d9264) the P-meter goes to 0, flight ends and p_sound_update/p_meter_hud_update stop the sound and hide the HUD. Log: "bind from XXXXXXXX". Callers found: PoleGoal 0x316940, DokanSide 0x2f586c, DokanWorldWarp 0x14a93c, WarpDoor 0x31950c, WarpCube 0x318cfc, WarpPorter 0x127cc4, WarpAreaPoint 0x145578, KoopaSwitch, Telescope, plus unnamed ones (top-entry pipe probably among 0x13a52c/0x1419d4/0x3157b0/0x319bb4/0x31ec00, unverified).

## Build 21: autoscroll edge pushes instead of kills
FrameOutChecker (ctor 0x15c504, init 0x15c388, vtable 0x3ca424, nerves 0x3f2770,
execute 0x35ee74). Frustum object at [this+96] (0x5c bytes, updated by 0x24de00
from the camera each frame): right axis +0, up +12, forward +24, eye +36,
half-width slope +48 / margin factor +52, half-height +56 / +60. Edge tests with a
100 margin: left 0x3302c8 (always), right 0x33034c ([this+105], name
...LeftRightBottom), bottom 0x3303c8 ([this+106], ...LeftBottom / ...LeftRightBottom).
Any miss: [this+100]++ and at 30 game frames kill 0x2d19a0.
Hook 0x35ef54 (failure branch, `ldr r0,[r4,#100]`) -> sm3dl_frame_out: left/right
miss moves the player pose ([player+20]+4) back inside along the horizontal camera
right axis (max 60/frame) and sets the counter to -1. More than 150 out (a wall
held him back, or a camera cut): no push, original count -> squish/kill. Bottom
miss: original kill. Above the top edge (height > half-height) or depth <= 0: counter cleared, no kill (the side planes converge toward the eye, so flying high over a low autoscroll camera failed the left test everywhere; 3-5 SweetsScrollStage killed him). 3-5 = SweetsScrollStage per ObjectData/GameSystemDataTable.szs CourseList.byml (World 3: DesertRuin, AquariumSwim, toad house, SkyChikuwa, MountainRope, SweetsScroll, FortressSpike). 2-Airship: plain FrameOutChecker 168 (left only), on while
SwitchKeepOnArea 9/20 hold switch 44.

## Pause menu P-sound icon
- Layout screen/update come from LayoutData/<archive>/InitLayoutActor.byml (Executor Update/Draw names, matched against the execute tables). PauseSoundToggleIcon = CounterPowerMeterRun-style copy of CounterTimeLimitMini with PauseMenu's byml (Update 2D pause-ignored, Draw 2D pause bottom screen), lyt width 320, root (58, 98+105*1.4) scale 1.4 (icon left of Mario's head, screen pixel (218, 22), touch box x 192-244; x 73 was covered by a two-digit lives count, x 43 by the star coins; root scale also scales the -105 child offset); glyphs U+E003/E004 = P-wing lit/unlit + speaker.
- Made next to the HUD counter at player init; shown from a hook in PauseMenuLayoutActor exeSelect (0x32153c `mov r4, r0`, r0 = menu), hidden by the next gameplay frame.
- Touch: list = *0x3e26bc, [list+208] count, X = [[list+216]]; [X+16] bit0 hold, bit1 trigger, bit2 release. Position (floats, bottom-screen pixels) via 0x1d7a3c(0) (= X+4+272). Layout space = (x-160, 120-y).
- Switch is RAM only (sm3ds_options bit 0 / PC static): on at every boot.

## 7-3 / 7-4 death areas and HUD after respawn (2026-12-16)
- 7-3 = RopeClimbStage, 7-4 = InsideClockStage (CourseList World 7: UnderseaTunnel, NeedleRoller, toad house, RopeClimb, InsideClock, WoodFall, BattleShipRoller).
- DeathArea boxes: y from pos_y up by 1000*scale_y, x/z +-500*scale around pos (checked against 3-4 l_id 77 = y 750..4050). build_stage_fixes.py buries the mid-air ones: 7-3 l_id 10/11/30/31/32/39, 7-4 l_id 5/23/29/30/34-37. Floors (7-3 0/19/21, 7-4 3) and 7-4 outer walls 19-22 stay.
- HUD missing after a death in flight: the respawned PlayerActor gets its counters at the old addresses, so p_meter_hud_update saw no new counter and kept hud_shown = true (no appear). sm3dl_hud_player_init now clears hud_counter/hud_shown and ps_counter/ps_shown.
