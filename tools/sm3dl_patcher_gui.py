"""Tanooki Flight patcher window: the same steps as tools/sm3dl_patcher.py.

    python tools/sm3dl_patcher_gui.py     (or pythonw, for no console window)

Pick your decrypted European ROM, choose 3DS or PC, choose where the files go, press Patch.
"""
import math
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sm3dl_patcher as patcher  # noqa: E402

# colours: a warm leaf-and-acorn palette
BG = '#fdf3e1'        # cream
CARD = '#fffaf0'
INK = '#5a3a1e'       # dark brown text
SOFT = '#9a7550'
TAIL = '#c98a4b'      # tail fur
STRIPE = '#6b3f1f'    # tail stripes
TIP = '#f6e3c3'
LEAF = '#7cb342'
BUTTON = '#e8954a'
BUTTON_HOT = '#f2a85e'
LOG_BG = '#fbeed6'
EXE = 'SuperMario3DLandRecompiled.exe'


def pick_font(root, names, size, weight='normal'):
    have = set(font.families(root))
    for n in names:
        if n in have:
            return (n, size, weight)
    return ('TkDefaultFont', size, weight)


class Tail:
    """A striped tanooki tail on a canvas: a chain of fur puffs that curls and wags.
    Horizontal: it leaves the base to the right and the tip curls up."""

    PUFFS = 16
    START, CURL = 0.3, 0.075  # direction at the base (radians, 0 = right, + = down), bend per puff
    FLAP = 0.06               # flap bend per puff at the tip (radians)

    def __init__(self, canvas, base_x, base_y):
        self.c, self.bx, self.by = canvas, base_x, base_y
        self.t = 0.0
        self.speed = 1.0    # wag speed: 1 idle, 3 busy
        self.happy = 0      # frames of a happy hop after a patch
        self.items = []
        self.draw()

    def points(self):
        # the base stays put; the tail flaps up and down, more toward the tip, the tip trailing
        # a little behind the middle like a wave going out along it
        x, y = self.bx, self.by
        angle = self.START
        pts = []
        for i in range(self.PUFFS):
            f = i / (self.PUFFS - 1)
            r = 14 + 13 * math.sin(math.pi * f * 0.8)  # bushy, then a round full end (no thin knob)
            pts.append((x, y, r, i))
            step = 9.5
            angle -= self.CURL + self.FLAP * f * math.sin(self.t - 1.6 * f)
            x += math.cos(angle) * step
            y += math.sin(angle) * step
        return pts

    def draw(self):
        for it in self.items:
            self.c.delete(it)
        self.items = []
        pts = self.points()
        for x, y, r, i in pts:  # soft shadow
            self.items.append(self.c.create_oval(x - r + 4, y - r + 5, x + r + 4, y + r + 5,
                                                 fill='#ecd9b8', outline=''))
        for x, y, r, i in pts:
            colour = STRIPE if (i // 3) % 2 == 1 else TAIL  # rings, dark at the tip
            self.items.append(self.c.create_oval(x - r, y - r, x + r, y + r, fill=colour, outline=''))
        # a little shine on the fur
        x, y, r, _ = pts[self.PUFFS // 2]
        self.items.append(self.c.create_oval(x - r * 0.5, y - r * 0.7, x - r * 0.05, y - r * 0.35,
                                             fill='#e7b47e', outline=''))

    def tick(self):
        self.t += 0.09 * (self.speed + (2.0 if self.happy else 0.0))  # a quick happy flap after a patch
        if self.happy:
            self.happy -= 1
        self.draw()


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.busy = False
        self.out_done = None
        root.title('Tanooki Flight Patcher')
        root.configure(bg=BG)
        root.resizable(False, False)
        self.f_title = pick_font(root, ['Segoe Print', 'Comic Sans MS', 'Chalkboard SE'], 20, 'bold')
        self.f_sub = pick_font(root, ['Segoe Print', 'Comic Sans MS', 'Chalkboard SE'], 10)
        self.f_ui = pick_font(root, ['Segoe UI', 'Helvetica'], 10)
        self.f_bold = pick_font(root, ['Segoe UI', 'Helvetica'], 10, 'bold')
        self.f_big = pick_font(root, ['Segoe Print', 'Comic Sans MS', 'Segoe UI'], 14, 'bold')
        self.f_log = pick_font(root, ['Cascadia Mono', 'Consolas', 'Courier New'], 9)

        top = tk.Frame(root, bg=BG)
        top.pack(fill='x', padx=18, pady=(14, 4))
        leaf = tk.Canvas(top, width=64, height=64, bg=BG, highlightthickness=0)
        leaf.pack(side='left')
        leaf.create_polygon(8, 46, 30, 12, 58, 20, 40, 54, fill=LEAF, outline='#558b2f', smooth=True, width=2)
        leaf.create_line(14, 44, 50, 22, fill='#558b2f', width=2)
        self.tail = None
        words = tk.Frame(top, bg=BG)
        words.pack(side='left', padx=(6, 0), anchor='center')
        tk.Label(words, text='Tanooki Flight', font=self.f_title, fg=INK, bg=BG).pack(anchor='w')
        tk.Label(words, text='Fill the P-meter, take to the sky!', font=self.f_sub, fg=SOFT,
                 bg=BG).pack(anchor='w')
        tk.Label(words, text='Super Mario 3D Land mod patcher', font=self.f_ui, fg=SOFT,
                 bg=BG).pack(anchor='w', pady=(6, 0))

        card = tk.Frame(root, bg=CARD, highlightbackground='#ead2ad', highlightthickness=2)
        card.pack(fill='x', padx=18, pady=6)

        self.rom = tk.StringVar()
        self.target = tk.StringVar(value='3ds')
        self.out = tk.StringVar()
        self.row(card, '1', 'Your ROM', 'Decrypted European ROM (.3ds, .cci or .cxi)', self.rom, self.pick_rom)
        tf = tk.Frame(card, bg=CARD)
        tf.pack(fill='x', padx=14, pady=(4, 2))
        tk.Label(tf, text='2', font=self.f_big, fg='white', bg=BUTTON, width=2).pack(side='left')
        tk.Label(tf, text='Play it on', font=self.f_bold, fg=INK, bg=CARD).pack(side='left', padx=(8, 10))
        for value, label in [('3ds', '3DS  (Luma3DS)'), ('pc', 'PC  (the recomp)')]:
            tk.Radiobutton(tf, text=label, value=value, variable=self.target, font=self.f_ui, fg=INK, bg=CARD,
                           activebackground=CARD, selectcolor=TIP, command=self.target_changed,
                           cursor='hand2').pack(side='left', padx=4)
        self.out_hint = self.row(card, '3', 'Put it in', '', self.out, self.pick_out)
        self.target_changed()

        self.button = tk.Label(root, text='Patch!', font=self.f_big, fg='white', bg=BUTTON, padx=30, pady=6,
                               cursor='hand2')
        self.button.pack(pady=(8, 6))
        self.button.bind('<Button-1>', lambda e: self.start())
        self.button.bind('<Enter>', lambda e: self.button.config(bg=BUTTON_HOT) if not self.busy else None)
        self.button.bind('<Leave>', lambda e: self.button.config(bg=BUTTON) if not self.busy else None)

        self.log = tk.Text(root, height=9, width=70, font=self.f_log, bg=LOG_BG, fg=INK, relief='flat',
                           padx=10, pady=8, wrap='word', state='disabled', highlightthickness=0)
        self.log.pack(padx=18, pady=(0, 6))
        bottom = tk.Frame(root, bg=BG)
        bottom.pack(fill='x', padx=18, pady=(0, 12))
        self.open_btn = tk.Button(bottom, text='Open the folder', font=self.f_ui, fg=INK, bg=TIP, relief='flat',
                                  activebackground='#f0d6aa', cursor='hand2', command=self.open_out)
        tk.Label(bottom, text='Nothing from Nintendo ships with this tool: everything is built from your ROM.',
                 font=self.f_ui, fg=SOFT, bg=BG).pack(side='left')
        self.say('Hi! Pick your ROM, choose where you play, and press Patch!')
        self.make_tail()
        self.animate()
        self.poll()

    # ---- the tail: its own see-through window, sticking out of the bottom right corner ----
    TAIL_W, TAIL_H, TUCK = 200, 150, 18  # TUCK: pixels of the base that sit over the window's edge
    BASE_Y = 82                           # base height in the tail window (room for the tip above)

    def make_tail(self):
        key = '#ff00fe'  # drawn transparent
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        try:
            win.attributes('-transparentcolor', key)
        except tk.TclError:  # no per-colour transparency here (not Windows): no tail
            win.destroy()
            return
        win.configure(bg=key)
        win.transient(self.root)
        c = tk.Canvas(win, width=self.TAIL_W, height=self.TAIL_H, bg=key, highlightthickness=0)
        c.pack()
        self.tail_win = win
        self.tail = Tail(c, self.TUCK, self.BASE_Y)
        self.tail_at = None
        # only the main window's own events (every widget inside it reports to it too)
        mine = lambda f: lambda e: f() if e.widget is self.root else None  # noqa: E731
        self.root.bind('<Configure>', mine(self.place_tail), add='+')
        self.root.bind('<Unmap>', mine(win.withdraw), add='+')
        self.root.bind('<Map>', mine(lambda: (win.deiconify(), self.place_tail())), add='+')
        self.root.after(50, self.place_tail)

    def place_tail(self):
        if not self.tail:
            return
        r = self.root
        x = r.winfo_rootx() + r.winfo_width() - self.TUCK
        y = r.winfo_rooty() + r.winfo_height() - self.BASE_Y - 40
        if (x, y) != self.tail_at:  # moving it must not set off another move
            self.tail_at = (x, y)
            self.tail_win.geometry(f'{self.TAIL_W}x{self.TAIL_H}+{x}+{y}')

    def row(self, parent, num, title, hint, var, command):
        f = tk.Frame(parent, bg=CARD)
        f.pack(fill='x', padx=14, pady=(10, 2))
        tk.Label(f, text=num, font=self.f_big, fg='white', bg=BUTTON, width=2).pack(side='left')
        tk.Label(f, text=title, font=self.f_bold, fg=INK, bg=CARD, width=9, anchor='w').pack(side='left', padx=8)
        tk.Entry(f, textvariable=var, font=self.f_ui, width=44, relief='flat', bg=LOG_BG, fg=INK,
                 insertbackground=INK).pack(side='left', ipady=4)
        tk.Button(f, text='Browse...', font=self.f_ui, fg=INK, bg=TIP, relief='flat', activebackground='#f0d6aa',
                  cursor='hand2', command=command).pack(side='left', padx=(8, 0))
        h = tk.Label(parent, text=hint, font=self.f_ui, fg=SOFT, bg=CARD, anchor='w')
        h.pack(fill='x', padx=(62, 14), pady=(0, 6))
        return h

    # ---- choices ----
    def default_out(self):
        rom = self.rom.get().strip()
        if self.target.get() == '3ds' and rom:
            return str(Path(rom).resolve().parent / 'SM3DL Tanooki Flight (3DS)')
        return ''

    def target_changed(self):
        if self.target.get() == '3ds':
            self.out_hint.config(text='A new folder; its "luma" folder then goes on your SD card')
        else:
            self.out_hint.config(text=f'The PC game folder (the one with {EXE})')
        self.out.set(self.default_out())

    def pick_rom(self):
        f = filedialog.askopenfilename(title='Your Super Mario 3D Land ROM', filetypes=[
            ('3DS ROM', '*.3ds *.cci *.cxi'), ('All files', '*.*')])
        if f:
            self.rom.set(f)
            if not self.out.get() or self.target.get() == '3ds':
                self.out.set(self.default_out())

    def pick_out(self):
        d = filedialog.askdirectory(title='Where should the patched files go?')
        if d:
            self.out.set(d)

    # ---- patching ----
    def say(self, text):
        self.log.config(state='normal')
        self.log.insert('end', text + '\n')
        self.log.see('end')
        self.log.config(state='disabled')

    def start(self):
        if self.busy:
            return
        rom, out, target = self.rom.get().strip(), self.out.get().strip(), self.target.get()
        if not rom or not Path(rom).is_file():
            self.say('Hmm, I need your ROM first (step 1).')
            return
        if not out:
            self.say('Where should the files go? (step 3)')
            return
        if target == 'pc' and not (Path(out) / EXE).is_file():
            self.say(f'That folder has no {EXE}. Pick the PC game folder.')
            return
        self.busy = True
        self.out_done = None
        self.open_btn.pack_forget()
        if self.tail:
            self.tail.speed = 3.0
        self.button.config(text='Patching...', bg=SOFT, cursor='watch')
        self.say('')
        threading.Thread(target=self.work, args=(Path(rom), Path(out), target), daemon=True).start()

    def work(self, rom, out, target):
        patcher.log = lambda m: self.q.put(('log', m))
        try:
            self.q.put(('log', 'Checking the ROM...'))
            rom = patcher.validate_decrypted_rom(rom)
            if target == 'pc':
                patcher.build_romfs(rom, out / 'userdata' / 'mods' / patcher.TITLE.lower() / 'romfs')
                self.q.put(('done', (out, 'All set! Start the PC game and get flying.')))
            else:
                patcher.build_3ds(rom, out)
                self.q.put(('done', (out, 'All set! Copy the "luma" folder to the root of your SD card, then '
                                          'hold SELECT while turning the 3DS on and tick "Enable game patching".')))
        except Exception as e:  # shown in the window, not a console
            self.q.put(('fail', str(e) or type(e).__name__))

    def poll(self):
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind == 'log':
                    self.say(value)
                    continue
                self.busy = False
                if self.tail:
                    self.tail.speed = 1.0
                self.button.config(text='Patch!', bg=BUTTON, cursor='hand2')
                if kind == 'done':
                    out, msg = value
                    self.out_done = out
                    self.say(msg)
                    if self.tail:
                        self.tail.happy = 36
                    self.open_btn.pack(side='right')
                else:
                    self.say('Oh no: ' + value)
        except queue.Empty:
            pass
        self.root.after(80, self.poll)

    def animate(self):
        if self.tail:
            self.tail.tick()
            # keep the tail just above the main window: other windows can come between them,
            # and a borderless window gets no owner stacking from Windows
            self.tail_frames = getattr(self, 'tail_frames', 0) + 1
            if self.tail_frames % 10 == 0 and self.tail_win.winfo_ismapped():
                self.tail_win.lift(self.root)
        self.root.after(33, self.animate)

    def open_out(self):
        if self.out_done and self.out_done.exists():
            if sys.platform == 'win32':
                os.startfile(self.out_done)
            else:
                subprocess.run(['open' if sys.platform == 'darwin' else 'xdg-open', str(self.out_done)])


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
