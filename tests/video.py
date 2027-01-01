# SPDX-License-Identifier: GPL-3.0-only
"""Compile a test-only scripted navigator and capture real emulator VRAM.

No X server required. Production key handling is replaced only in staged source.
Requires DOSBox, Turbo C and Pillow. Never writes outside build/.
"""
from pathlib import Path
import os
import shutil
import subprocess as sp
import hashlib
import re
import sys
from PIL import Image
from dosbuild import compile_dos
from doszip import compile_app
from ui_build import root, base, toolchain, env, dos, build_ui, require_prebuilt
sys.path.insert(0, str(root / 'tools'))
from vram import decode, palette
if os.environ.get('NW_UI_PREBUILT') == '1':
    require_prebuilt()
else:
    build_ui()

def baseline_compare(work):
    if not os.environ.get('NW_COMPARE_OLD_VRAM'): return
    before = root/'build/speed-before/video'/work.name
    if not before.exists() or (before/'KEYS.TXT').read_text() != (work/'KEYS.TXT').read_text(): return
    frames = sorted(before.glob('F*.BIN'))
    for frame in frames:
        assert (work/frame.name).read_bytes() == frame.read_bytes(), (work.name,frame.name,'baseline VRAM differs')
    print('PASS:',work.name,len(frames),'byte-exact before/after VRAM comparisons',flush=True)

def native_label(image, mode, x, y, text, color=0, background=15):
    size, advance = {'cga': ('5x8', 6), 'ega': ('6x12', 7), 'vga': ('8x16', 8)}[mode]
    source = (root/'assets/fonts'/('spleen-'+size+'.bdf')).read_text()
    glyphs = {}
    for block in re.findall(r'STARTCHAR .*?\n(.*?)ENDCHAR', source, re.S):
        code = int(re.search(r'^ENCODING (\d+)', block, re.M)[1])
        glyphs[code] = [int(value,16) for value in block.split('BITMAP\n')[1].strip().splitlines()]
    expected = Image.new('RGB', (len(text)*advance, int(size.split('x')[1])), palette[background])
    for col, char in enumerate(text):
        for row, bits in enumerate(glyphs[ord(char)]):
            for dx in range(advance):
                if bits & (128 >> dx): expected.putpixel((col*advance+dx,row),palette[color])
    actual = image.crop((x,y,x+expected.width,y+expected.height))
    assert actual.tobytes() == expected.tobytes(), (mode,'native document text',text)

for machine, mode in [('cga','text'), ('cga','cga'), ('ega','ega'), ('vgaonly','vga'), ('hercules','text')]:
    work = base / (machine + '-' + mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir()
    shutil.copy2(base / 'UITEST.EXE', work / 'UITEST.EXE')
    (work / 'LEFT').mkdir(); (work / 'RIGHT').mkdir(); (work / 'LEFT/SUB').mkdir()
    content = b'Hello from Nightwatch.\r\n' * 70
    (work / 'LEFT/ALPHA.TXT').write_bytes(content)
    (work / 'LEFT/BETA.BIN').write_bytes(bytes(range(256)) * 300 + b'ABC')
    (work / 'LEFT/ZERO.BIN').write_bytes(b'')
    for name in ('DEMO.EXE', 'IMAGE.PCX', 'PACK.ZIP', 'README.TXT'):
        (work / 'LEFT' / name).write_bytes(b'Icon sample\r\n')
    # Each key is consumed after a VRAM capture; named indices identify hex pages.
    keys = [0x3b00, 27, 9, 9, 0x4700, 0x5000, 0x5000,
            0x3d00, 0x5100, 0x4900, 0x3e00]
    checks = {'toggle_hex': len(keys)}
    keys += [0x4f00, 0x4700, 0x3e00, 27, 0x5000, 0x5600]
    checks['binary_start'] = len(keys)
    keys += [0x5100]
    checks['binary_next'] = len(keys)
    keys += [0x3e00]
    checks['binary_position_text'] = len(keys)
    keys += [0x3e00]
    checks['binary_position_hex'] = len(keys)
    keys += [0x4f00]
    checks['binary_end'] = len(keys)
    keys += [0x4800, 0x5000, 0x4700, 0x3e00]
    checks['binary_text'] = len(keys)
    keys += [27, 0x4f00, 0x5600]
    checks['empty'] = len(keys)
    keys += [0x5100, 0x4f00, 0x4700, 0x3e00, 27,
             0x4700, 0x5000, 0x5000, 0x3f00, 13,
             0x4100, ord('N'), ord('E'), ord('W'), 13,
             9, 0x4f00, 0x4200, ord('y'), 9]
    if machine == 'vgaonly':
        keys += [0x3c00, ord('c'), 0x3c00, ord('e'), 0x3c00, ord('v')]
    else:
        keys += [0x3c00, ord('c') if machine == 'hercules' else ord('v'), 27]
    keys += [0x3c00, ord('t'), 0x4400]
    (work / 'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    dos(work, [r'UITEST /' + mode + r' D:\LEFT D:\RIGHT', 'echo RETURNED>EXIT.OK'], machine)
    assert (work / 'EXIT.OK').exists()
    assert (work / 'LEFT/BETA.BIN').read_bytes() == bytes(range(256))*300+b'ABC'
    assert (work / 'LEFT/ZERO.BIN').stat().st_size == 0
    assert (work / 'LEFT/NEW').is_dir(), (machine, 'mkdir failed')
    assert not (work / 'RIGHT/ALPHA.TXT').exists(), (machine, 'delete failed')
    frames = sorted(work.glob('F*.BIN'))
    assert all(int(f.read_text().split()[12])==1 for f in work.glob('F*.POS')), (mode,'capacity must be sampled once per drive')
    assert len(frames) >= 20, (machine, 'script stopped early', len(frames))
    images = [decode(f) for f in frames]
    # Compare every shortcut and full command with the actual DOS display.
    actions = ('Help','Mode','View','Edit','Copy','Move','Mkdir','Delete','Drive','Quit')
    if mode == 'text':
        row = frames[0].read_bytes()[3+24*160:4003:2].decode('cp437')
        assert row == ('F1Help  F2Mode  F3View  F4Edit  F5Copy  F6Move  '
                       'F7Mkdir F8Delete F9Drive F10Quit'), (machine,row)
    else:
        advance, height = {'cga':(6,8),'ega':(7,12),'vga':(8,16)}[mode]
        y = images[0].height - height - 1
        left = (4,64,124,184,244,304,364,432,508,576)
        for i, action in enumerate(actions):
            key = f'F{i+1}'
            x = left[i]
            name_x = x + len(key)*advance + 4
            assert name_x + len(action)*advance <= (left[i+1] if i<9 else 640)
            native_label(images[0],mode,x,y,key,15,0 if mode=='cga' else 1)
            native_label(images[0],mode,name_x,y,action,0,15 if mode=='cga' else 7)
    if mode == 'vga': images[checks['binary_start']].save(base/'hex.png')
    if mode == 'text':
        for index, expected in [(8, 'Line 1 / 70'), (9, 'Line 24 / 70'), (10, 'Line 1 / 70')]:
            header = frames[index].read_bytes()[3:163:2].decode('ascii')
            assert expected in header, (machine, index, header)
        cells = frames[0].read_bytes()[3:4003]
        for x, y, code in [(0,1,201),(39,1,187),(40,1,201),(79,1,187),(0,21,200),(79,21,188)]:
            assert cells[(y*80+x)*2] == code, (machine, 'CP437 frame', x, y)
        assert cells[(24*80+1)*2+1] != cells[(24*80+2)*2+1], 'Footer key colors must differ'
    else:
        # Folder glyphs must remain recognizable outlines in every mode.
        image = images[0]
        # Both panel borders meet the screen edge; no desktop strips remain.
        for x in (0, 639):
            assert image.getpixel((x, 50)) == palette[0], (mode, 'outer panel border', x)
        y = {'cga': 29, 'ega': 50, 'vga': 54}[mode]
        icon = image.crop((16,y,32,y+{'cga': 8, 'ega': 16, 'vga': 16}[mode]))
        colors = icon.getcolors(256)
        assert len(colors) >= 2, (mode, 'icon layers')
        if mode == 'cga':
            black = sum(n for n, color in colors if color == (0,0,0))
            assert 8 < black < 100, 'CGA folder must not be a solid block'
        if mode == 'vga':
            # Check actual VRAM, including transparent pixels on a selected row.
            for row,name in enumerate(('parent','folder','document','binary','program','image','archive')):
                sprite=Image.open(root/'assets/icons-v130'/('quickmenu-'+name+'.png')).convert('RGBA')
                expected=Image.new('RGBA',(16,16),(*palette[1 if row==0 else 15],255))
                expected.alpha_composite(sprite)
                actual=image.crop((16,37+row*17,32,53+row*17))
                assert actual.tobytes()==expected.convert('RGB').tobytes(),('VGA icon pixels',name)

    for index in [0, 1, 8]:
        colors = images[index].getcolors(640 * 480)
        assert len(colors) >= 2, (machine, index, 'blank')
        assert sum(n for n,c in colors if max(c) > 140) > 1000, (machine, index, 'missing glyphs')
    if mode == 'text':
        help_text = frames[1].read_bytes()[3:4003:2].decode('cp437')
        commit = (root/'src/BUILD.H').read_text().split('NW_BUILD_COMMIT "')[1].split('"')[0]
        for caption in ('Nightwatch v'+(root/'VERSION').read_text().strip(),
                        'github.com/ifilot/nightwatch', commit):
            assert caption in help_text, ('help metadata', caption)
    else:
        # Native Help contains a document viewport and fixed modal chrome.
        assert images[1].tobytes() != images[0].tobytes()
    # Full/partial binary rows and empty files, using actual text VRAM.
    if mode == 'text': page_rows = 22
    else:
        font_h = {'cga':8,'ega':12,'vga':16}[mode]
        page_rows = (images[0].height - 20 - 4*font_h - 62)//(font_h+2)-1
    page_bytes = page_rows * 16
    last_offset = (76803 - 1) // page_bytes * page_bytes
    for name in checks:
        assert sum(n for n,c in images[checks[name]].getcolors(640*480) if max(c)>140) > 1000
    assert images[checks['binary_start']].tobytes() != images[checks['binary_next']].tobytes()
    assert images[checks['binary_start']].tobytes() != images[checks['binary_end']].tobytes()
    if mode == 'text':
        def row_at(name, y):
            cells = frames[checks[name]].read_bytes()[3:4003]
            return cells[y*160:(y+1)*160:2].decode('ascii', errors='replace')
        assert row_at('toggle_hex', 0).startswith(' Hex:')
        assert row_at('toggle_hex', 2)[10:15] == '48 65'
        assert row_at('binary_start', 2).startswith('00000000  00 01 02')
        assert row_at('binary_start', 2)[61:79] == '|................|'
        assert row_at('binary_next', 2).startswith(f'{page_bytes:08X}')
        assert row_at('binary_position_text', 0).startswith(' View:')
        assert row_at('binary_position_hex', 2).startswith(f'{page_bytes:08X}')
        assert row_at('binary_end', 2).startswith(f'{last_offset:08X}')
        tail_row = 2 + (76800-last_offset)//16
        assert row_at('binary_end', tail_row).startswith('00012C00  41 42 43 ')
        assert row_at('binary_end', tail_row)[61:79] == '|ABC             |'
        assert 'EOF' in row_at('binary_end', 24)
        assert row_at('binary_text', 0).startswith(' View:')
        assert row_at('empty', 2).strip() == ''
        assert '00000000/00000000' in row_at('empty', 24) and 'EOF' in row_at('empty', 24)
    else:
        f = {'cga':8,'ega':12,'vga':16}[mode]
        w = {'cga':6,'ega':7,'vga':8}[mode]
        data_y = 10 + 2*f + 28 + f+2
        accent = 0 if mode=='cga' else 1
        native_label(images[checks['binary_start']],mode,40,data_y,'00000000',accent)
        native_label(images[checks['binary_start']],mode,40+10*w,data_y,
                     '0001 0203 0405 0607 0809 0A0B 0C0D 0E0F')
        native_label(images[checks['binary_start']],mode,40+51*w,data_y,'|................|',accent)
        native_label(images[checks['binary_next']],mode,40,data_y,f'{page_bytes:08X}',accent)
        native_label(images[checks['binary_end']],mode,40,data_y,f'{last_offset:08X}',accent)
        tail_row = (76800-last_offset)//16
        native_label(images[checks['binary_end']],mode,40+51*w,data_y+tail_row*(f+2),'|ABC             |',accent)
        # Fixed title/path chrome survives paging and the inset paper stays white.
        for name in ('binary_next','binary_end'):
            assert images[checks[name]].crop((18,10,622,10+2*f+24)).tobytes() == images[checks['binary_start']].crop((18,10,622,10+2*f+24)).tobytes()
        assert images[checks['empty']].getpixel((606,10+2*f+30)) == palette[15]
    # Selection motion must change the actual rendered pixels.
    assert images[5].tobytes() != images[6].tobytes()
    assert (work / 'F000.BIN').read_bytes()[0] == ['text','cga','ega','vga'].index(mode)
    assert frames[-1].read_bytes()[0] == 0, (machine, 'F2 did not return to text')
    actual_modes = {f.read_bytes()[0] for f in frames}
    expected_modes = {'cga-text': {0}, 'cga-cga': {0,1}, 'ega-ega': {0,2}, 'vgaonly-vga': {0,1,2,3}, 'hercules-text': {0}}
    assert actual_modes == expected_modes[machine + '-' + mode], (machine, actual_modes)
    baseline_compare(work)
    print('PASS:', machine, mode, len(frames), 'VRAM captures; help, text/hex viewers, paging, empty/tail rows, copy, mkdir, delete, F2, exit', flush=True)
print('PASS: all four renderers and monochrome text with the same backend/UI')

# Dense directories: assert the scroll boundary and inspect every actual rendered row.
# Expected capacities are product requirements, not values obtained from graph_rows.
for machine, mode, capacity in [('cga','text',17), ('cga','cga',18), ('ega','ega',15), ('vgaonly','vga',22)]:
    work = base / ('density-' + mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE', work/'UITEST.EXE')
    for i in range(40): (work/'LEFT'/f'FILE{i:02d}.TXT').write_bytes(b'density sample')
    # Move to the last initial row, mark it, then cross the scroll boundary.
    keys = [0x5000]*(capacity-1) + [0x5200, 9, 9, 0x5100, 0x4900,
                                   0x4f00, 0x4700] + [ord('W')]*100 + [27, 0x4400]
    (work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    dos(work, [r'UITEST /'+mode+r' D:\LEFT D:\RIGHT', 'echo RETURNED>EXIT.OK'], machine)
    assert (work/'EXIT.OK').exists()
    def position(index): return list(map(int,(work/f'F{index:03d}.POS').read_text().split()))
    assert position(0)[1] == capacity
    assert position(capacity-1)[3:5] == [0,capacity-1], (mode,'last visible row scrolled early')
    assert position(capacity)[3:5] == [1,capacity], (mode,'scroll boundary')
    assert position(capacity+2)[3:5] == [1,capacity], (mode,'pane switching lost selection')
    first = decode(work/'F000.BIN')
    boundary = decode(work/f'F{capacity:03d}.BIN')
    end_index = capacity+5
    assert position(end_index)[3:5] == [41-capacity,40], (mode,'End')
    last = decode(work/f'F{end_index:03d}.BIN')
    assert position(capacity+6)[3:5] == [0,0], (mode,'Home')
    if mode != 'text':
        start, pitch, font_h = {'cga':(21,8,8), 'ega':(33,17,12), 'vga':(37,17,16)}[mode]
        # Each unselected row contains a distinct filename and no overlapping neighbor.
        for row in range(1,capacity):
            text_y = start+row*pitch+(pitch-font_h)//2
            crop = first.crop((40,text_y,150,text_y+font_h))
            assert any(min(pixel)<100 for pixel in crop.getdata()), (mode,'missing row',row)
        y = start+(capacity-1)*pitch+(pitch-font_h)//2
        selected = boundary.crop((40,y,150,y+font_h))
        bg = (0,0,0) if mode=='cga' else palette[1]
        # Highlight reaches each inner border, including the scrollbar lane.
        for x in (1, 310, 314):
            assert boundary.getpixel((x,y)) == bg, (mode,'selection edge',x)
        for x in (0, 315):
            assert boundary.getpixel((x,y)) == palette[0], (mode,'panel border',x)
        assert sum(pixel==bg for pixel in selected.getdata()) > 200, (mode,'last row clipped')
        mark_y = start+(capacity-2)*pitch+pitch//2
        assert boundary.getpixel((6,mark_y)) == ((0,0,0) if mode=='cga' else palette[14]), (mode,'mark disappeared')
        if mode != 'cga':
            for image in (first, boundary, last):
                for row in range(capacity):
                    separator = image.crop((1,start+row*pitch+16,310,start+row*pitch+17))
                    assert separator.getcolors() == [(309,palette[15])], (mode,'file separator',row)
        # A real proportional scrollbar reaches the bottom with End.
        track = capacity*pitch
        thumb = max(8,capacity*track//41)
        x = 316-6
        thumb_color = (0,0,0) if mode=='cga' else palette[8]
        assert first.getpixel((x,start+pitch)) == thumb_color
        assert last.getpixel((x,start+track-pitch-1)) == thumb_color
        assert first.getpixel((x,start+track-1)) != thumb_color
        # Every footer label is a single line at the bottom, including the tenth key.
        footer_y = {'cga':190,'ega':336,'vga':462}[mode]
        assert len(first.crop((0,footer_y,640,first.height)).getcolors(640*20)) >= 2
        # Long command lines stay inside their field and preserve the footer.
        long_frame = decode(work/f'F{capacity+106:03d}.BIN')
        assert long_frame.crop((0,footer_y,640,first.height)).tobytes() == first.crop((0,footer_y,640,first.height)).tobytes()
    baseline_compare(work)
    print('PASS:',mode,capacity,'visible rows; scrolling, marking, pane focus, Home/End, scrollbar and command clipping',flush=True)

# Compare viewport copies with an independent forced-redraw executable, both panes.
# A prebuilt rerun can retain the standalone BIOS test entry points from a
# previous run. They must not join the navigator's wildcard object link.
for name in ('KEYTEST.OBJ', 'KEYCAN.OBJ', 'CANCEL.OBJ'):
    (base/name).unlink(missing_ok=True)
compile_dos(base, dos, 'REFBUILD',
    [r'set PATH=C:\TC;C:\TASM',
     r'tcc -DNW_DIAGNOSTICS -DNW_NO_SCROLL -1- -mm -IC:\TC\INCLUDE -c VIDEO.C > REFCOMP.LOG',
     r'tcc -mm -LC:\TC\LIB -eUIREF.EXE *.OBJ > REFLINK.LOG'],
    ['UIREF.EXE','VIDEO.OBJ'], ['REFCOMP.LOG','REFLINK.LOG'])
for machine,mode,capacity in [('cga','cga',18),('ega','ega',15),('vgaonly','vga',22)]:
    work=base/('scroll-'+mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE'); shutil.copy2(base/'UIREF.EXE',work/'UIREF.EXE')
    for side in ('LEFT','RIGHT'):
        for i in range(40): (work/side/f'FILE{i:02d}.TXT').write_bytes(b'scroll sample')
    moves=[0x4700]+[0x5000]*(capacity+4)+[0x4800]*8+[0x4f00,0x4700]
    keys=moves+[9]+moves+[0x5200,ord('+'),ord('-'),9,0x4400]
    (work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    dos(work,[r'UITEST /'+mode+r' D:\LEFT D:\RIGHT','echo RETURNED>EXIT.OK'],machine)
    assert (work/'EXIT.OK').exists()
    captures={f.name:hashlib.sha256(f.read_bytes()).digest() for f in work.glob('F*.BIN')}
    (work/'EXIT.OK').unlink()
    dos(work,[r'UIREF /'+mode+r' D:\LEFT D:\RIGHT','echo RETURNED>EXIT.OK'],machine)
    assert (work/'EXIT.OK').exists()
    assert captures=={f.name:hashlib.sha256(f.read_bytes()).digest() for f in work.glob('F*.BIN')},(mode,'viewport copy differs from redraw')
    print('PASS:',mode,len(captures),'copy/redraw comparisons: both panes, up/down, Home/End, focus and marks',flush=True)

# Viewer no-op keys must neither reread nor touch VRAM, including EOF/empty pages.
for machine, mode in [('cga','text'),('cga','cga'),('ega','ega'),('vgaonly','vga')]:
    work = base/('noop-'+mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE')
    (work/'LEFT/SHORT.TXT').write_bytes(b'A\tB\r\n'+b'W'*90+b'\n'+bytes([0,128,255]))
    (work/'LEFT/ZERO.BIN').write_bytes(b'')
    keys = [0x5000,0x3d00,ord('?'),0x4900,0x4700,0x5100,0x3e00,
            ord('?'),0x4900,0x4800,0x4700,0x4f00,0x5100,27,
            0x4f00,0x5600,0x5100,0x4900,0x4700,0x4f00,ord('?'),0x3e00,ord('?'),27,0x4400]
    (work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    dos(work,[r'UITEST /'+mode+r' D:\LEFT D:\RIGHT','echo RETURNED>EXIT.OK'],machine)
    assert (work/'EXIT.OK').exists()
    def info(index): return list(map(int,(work/f'F{index:03d}.POS').read_text().split()))
    for first,last in [(2,6),(7,13),(16,21),(22,23)]:
        initial = (work/f'F{first:03d}.BIN').read_bytes()
        for index in range(first+1,last+1):
            assert (work/f'F{index:03d}.BIN').read_bytes() == initial,(mode,'no-op changed screen',index)
            assert info(index)[7:9] == info(first)[7:9],(mode,'no-op wrote VRAM or reread',index)
    assert info(7)[8] == info(2)[8]+1 and info(22)[8] == info(16)[8]+1
    if mode == 'text':
        header = (work/'F022.BIN').read_bytes()[3:163:2].decode('ascii')
        assert 'Line 0 / 0' in header, header
    print('PASS:',mode,'viewer no-op keys, EOF, empty file, tabs/wrapping, text/hex toggles: zero rereads and VRAM writes',flush=True)

# Native documents must restore their frame and re-open identical cell prompts.
for machine,mode in [('cga','cga'),('ega','ega'),('vgaonly','vga')]:
    work=base/('document-prompts-'+mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE')
    (work/'LEFT/README.TXT').write_bytes(b'Native document prompts\r\n'*60)
    keys=[0x5000,0x3d00,0x4100,27,0x4100,27,7,27,7,27,27,0x4400]
    (work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    dos(work,[r'UITEST /'+mode+r' D:\LEFT D:\RIGHT'],machine)
    frames=[(work/f'F{i:03d}.BIN').read_bytes() for i in range(len(keys))]
    assert frames[2]==frames[4]==frames[6]==frames[8]==frames[10],(mode,'native viewer restoration')
    assert frames[3]==frames[5] and frames[3]!=frames[2],(mode,'repeated Find prompt')
    assert frames[7]==frames[9] and frames[7]!=frames[2],(mode,'repeated Go prompt')
    assert frames[1]==frames[11],(mode,'document desktop restoration')
    print('PASS:',mode,'native document frame, repeated Find/Go prompts and desktop restoration',flush=True)

# Matching paths share enumeration, and mkdir/delete reload affected panes only.
for same in (False,True):
    work = base/('refresh-same' if same else 'refresh-distinct')
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE')
    for side in ('LEFT','RIGHT'):
        (work/side/'A.TXT').write_bytes(b'a'); (work/side/'B.TXT').write_bytes(b'b')
    keys = [0x5000,0x5200,ord('+'),ord('-'),0x5200,9,0x5000,0x5200,9,
            0x4100,ord('N'),13,0x4700,0x5000,0x4200,ord('y'),18,0x4400]
    (work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    right = 'LEFT' if same else 'RIGHT'
    dos(work,[r'UITEST /text D:\LEFT '+'D:'+chr(92)+right,'echo RETURNED>EXIT.OK'])
    assert (work/'EXIT.OK').exists() and not (work/'LEFT/N').exists()
    states=[list(map(int,f.read_text().split())) for f in sorted(work.glob('F*.POS'))]
    initial = 1 if same else 2
    assert states[0][9] == initial
    assert all(state[12]==1 for state in states[:-1]), ('drive sample reused across panes and operations',same)
    assert states[-1][12]==2, ('Ctrl-R resamples the shared drive once',same)
    assert states[3][10:12] == [2,0] and states[4][10:12] == [0,0]
    assert states[9][10:12] == [1,1],('independent pane marks',same)
    assert states[12][9] == initial+1 and states[12][10:12] == [0,0]
    assert states[16][9] == initial+(2 if same else 3) and states[17][9] == initial+(3 if same else 5)
    print('PASS: shared-directory snapshot' if same else 'PASS: affected-directory refresh', 'independent marks, mark-all/clear, refresh clears marks',flush=True)

# About must restore the desktop and show the same dialog via both entry paths.
version = (root/'VERSION').read_text().strip()
for machine, mode in [('cga','text'),('cga','cga'),('ega','ega'),('vgaonly','vga'),('hercules','text')]:
    work=base/('about-'+machine+'-'+mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE')
    (work/'KEYS.TXT').write_text('6800\n1b\n3b00\n41\nd\n4400\n')
    dos(work,[r'UITEST /'+mode+r' D:\LEFT D:\RIGHT'],machine)
    frames=[(work/f'F{i:03d}.BIN').read_bytes() for i in range(6)]
    assert frames[0]==frames[2]==frames[5],(mode,'About changed desktop')
    assert frames[1]==frames[4] and frames[1]!=frames[0],(mode,'About entry paths differ')
    if mode=='text':
        cells=frames[1][3:4003:2].decode('cp437')
        for caption in ('Nightwatch v'+version,'GPLv3','LICENSE.TXT','Spleen','BSD-2-Clause','FONTLIC.TXT','16pxls','Paul Mackenzie','ICONLIC.TXT'):
            assert caption in cells,(machine,caption)
    else:
        image=decode(work/'F001.BIN')
        assert image.getbbox(),mode
        if mode in ('ega', 'vga'):
            portrait=Image.open(root/'assets/about/gentlemen.png').convert('RGB')
            # Find a distinctive middle scanline, then compare every pixel
            # in actual four-plane VRAM to the authored 16-color artwork.
            at=image.tobytes().find(portrait.crop((0,88,144,89)).tobytes())
            assert at >= 0 and at % 3 == 0, (mode,'missing About artwork')
            px,py=(at//3)%640,(at//3)//640-88
            assert image.crop((px,py,px+144,py+176)).tobytes()==portrait.tobytes(), (mode,'About artwork planes')
            assert set(portrait.getdata()) <= set(palette)
            # Both border rings are exactly one pixel thick and touch the
            # unscaled image. Gray separates this inlay from the paper.
            for inset,color in ((1,8),(2,15)):
                for left,top,right,bottom in (
                        (px-inset,py-inset,px+144+inset,py-inset+1),
                        (px-inset,py+175+inset,px+144+inset,py+176+inset),
                        (px-inset,py-inset,px-inset+1,py+176+inset),
                        (px+143+inset,py-inset,px+144+inset,py+176+inset)):
                    assert image.crop((left,top,right,bottom)).getcolors()==[
                        ((right-left)*(bottom-top),palette[color])], (mode,'About inlay border')
            assert image.getpixel((px+146,py+88))==palette[7], (mode,'About inlay gutter')
            f={'ega':12,'vga':16}[mode]
            advance={'ega':7,'vga':8}[mode]
            width=max((len('Nightwatch v'+version)+5)*advance+52,
                      len('github.com/ifilot/nightwatch')*advance+28,
                      len('GPLv3 - no warranty. See LICENSE.TXT')*advance+44)+160
            # Credits must fit to the right of the portrait without overlap.
            native_label(image,mode,(640-width)//2+182,
                         py-4+(184-6*(f+2))//2,
                         'Two-pane file navigator for MS-DOS',1)
    print('PASS:',machine,mode,'About via Alt-F1 and Help/A; version/licenses and exact desktop restoration',flush=True)

# Query version from the actual executable without opening the UI.
version_work=base/'version-production'
if version_work.exists(): shutil.rmtree(version_work)
version_work.mkdir(); shutil.copy2(root/'build/NW.EXE',version_work/'NW.EXE')
dos(version_work,['NW /version > VERSION.LOG','NW --version > LONGVER.LOG','NW /? > USAGE.LOG'])
for name in ('VERSION.LOG','LONGVER.LOG'):
    assert (version_work/name).read_text().strip()=='Nightwatch v'+version
assert (version_work/'USAGE.LOG').read_text().startswith('NW [/text|/cga|/ega|/vga]')
print('PASS: production /version and --version agree with VERSION',flush=True)

# Compile a launcher that fills the real BIOS keyboard queue, then starts NW.
# This uses the production executable, without replacing key_read.
(base / 'KEYTEST.C').write_bytes((root / 'tests/KEYTEST.C').read_text().replace('\n', '\r\n').encode('ascii'))
compile_dos(base, dos, 'KEYBUILD', [r'set PATH=C:\TC;C:\TASM', r'tcc -1- -mm -IC:\TC\INCLUDE -LC:\TC\LIB -eKEYTEST.EXE KEYTEST.C > KEYCOMP.LOG'], ['KEYTEST.EXE'], ['KEYCOMP.LOG'])
production = base / 'production'
if production.exists(): shutil.rmtree(production)
production.mkdir(); (production / 'LEFT').mkdir(); (production / 'RIGHT').mkdir(); (production / 'LEFT/SUB').mkdir()
content = b'BIOS keyboard test\r\n'
(production / 'LEFT/ALPHA.TXT').write_bytes(content)
shutil.copy2(base / 'KEYTEST.EXE', production / 'KEYTEST.EXE')
shutil.copy2(root / 'build/NW.EXE', production / 'NW.EXE')
dos(production, ['KEYTEST > RESULT.LOG'])
assert (production / 'RIGHT/ALPHA.TXT').read_bytes() == content
assert 'returned 0' in (production / 'RESULT.LOG').read_text()
print('PASS: production NW.EXE with real BIOS keyboard events; About, F2, Tab, selection, Shift-F3, viewer F4, F5 and F10')

# Check the 8086 instruction target using the real executable and BIOS input.
# DOSBox-X has an explicit 8086 CPU core; ordinary DOSBox does not.
(production / 'RIGHT/ALPHA.TXT').unlink()
(base / 'XT.CONF').write_text('[cpu]\ncputype=8086\ncore=normal\ncycles=3000\n')
args = ['dosbox-x', '-fastlaunch', '-nogui', '-conf', str(root / 'tools/dosbox.conf'),
        '-conf', str(base / 'XT.CONF'), '-machine', 'cga']
for cmd in [f'mount d "{production}"', 'd:', 'KEYTEST /cga > XTRESULT.LOG', 'exit']:
    args += ['-c', cmd]
with (production / 'XT.LOG').open('w') as log:
    sp.run(args, env=env, stdout=log, stderr=log, check=True, timeout=45)
assert (production / 'RIGHT/ALPHA.TXT').read_bytes() == content
assert 'returned 0' in (production / 'XTRESULT.LOG').read_text()
print('PASS: production NW.EXE on DOSBox-X 8086 CPU + CGA, real BIOS input and file copy')

# Real BIOS input injected during a write: previous commits survive cancellation.
for name in ('KEYCAN.C','CANCEL.ASM'):
    (base/name).write_bytes((root/'tests'/name).read_text().replace('\n','\r\n').encode('ascii'))
compile_dos(base,dos,'CANBUILD',
    [r'set PATH=C:\TC;C:\TASM','tasm /mx CANCEL.ASM > CANASM.LOG',
     r'tcc -1- -ms -IC:\TC\INCLUDE -LC:\TC\LIB -eKEYCAN.EXE KEYCAN.C CANCEL.OBJ > CANCOMP.LOG'],
    ['KEYCAN.EXE','CANCEL.OBJ'],['CANASM.LOG','CANCOMP.LOG'])
cancel_work=base/'cancel-production'
if cancel_work.exists(): shutil.rmtree(cancel_work)
cancel_work.mkdir(); (cancel_work/'LEFT').mkdir(); (cancel_work/'RIGHT').mkdir()
first=b'committed before cancellation\r\n'; second=bytes(range(256))*100
(cancel_work/'LEFT/FIRST.TXT').write_bytes(first)
(cancel_work/'LEFT/SECOND.BIN').write_bytes(second)
for name in ('NW.EXE','KEYCAN.EXE'):
    shutil.copy2(root/'build/NW.EXE' if name=='NW.EXE' else base/name,cancel_work/name)
args=['dosbox-x','-fastlaunch','-nogui','-conf',str(root/'tools/dosbox.conf'),
      '-conf',str(base/'XT.CONF'),'-machine','cga']
for cmd in [f'mount d "{cancel_work}"','d:','KEYCAN /cga > RESULT.LOG','exit']: args+=['-c',cmd]
with (cancel_work/'DOSBOX.LOG').open('w') as log:
    sp.run(args,env=env,stdout=log,stderr=log,check=True,timeout=45)
assert 'returned 0; injected 1' in (cancel_work/'RESULT.LOG').read_text()
assert (cancel_work/'RIGHT/FIRST.TXT').read_bytes()==first
assert (cancel_work/'LEFT/SECOND.BIN').read_bytes()==second
assert not (cancel_work/'RIGHT/SECOND.BIN').exists()
assert not list((cancel_work/'RIGHT').glob('*.TMP'))
print('PASS: production 8086 BIOS Escape behind another key during transfer; current temporary removed, prior commit preserved',flush=True)

# The actual Ctrl-U workflow must extract into the inactive pane in every mode,
# restore the desktop, and feed skip decisions through the fresh modal reader.
import json
zip_manifest=json.loads((root/'tests/fixtures/zip/manifest.json').read_text())
for machine,mode in [('cga','text'),('cga','cga'),('ega','ega'),('vgaonly','vga')]:
    work=base/('zip-'+mode)
    if work.exists(): shutil.rmtree(work)
    work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
    shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE')
    shutil.copy2(root/'tests/fixtures/zip/WINPS.ZIP',work/'LEFT/PACK.ZIP')
    # First invocation copies all; second skips every existing file.
    keys=[0x5000,21,13,21,13]+[ord('S')]*5+[0x4400]
    (work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
    dos(work,[r'UITEST /'+mode+r' D:\LEFT D:\RIGHT'],machine)
    for name,info in zip_manifest.items():
        assert hashlib.sha256((work/'RIGHT'/name).read_bytes()).hexdigest()==info['sha256'],(mode,name)
    assert (work/'RIGHT/SUB/EMPTY').is_dir()
    assert not list((work/'RIGHT').rglob('*.TMP')) and not list((work/'RIGHT').rglob('*.BAK'))
    assert list(work.glob('P*.BIN')),(mode,'no extraction progress captured')
    print('PASS:',mode,'Ctrl-U ZIP extraction, Windows separator paths, skip prompts and progress',flush=True)

# ARJ uses the same Ctrl-U modal/progress path; validate format detection by
# content using a neutral .BIN filename rather than relying on its extension.
arj_manifest=json.loads((root/'tests/fixtures/arj/manifest.json').read_text())
work=base/'arj-vga'
if work.exists(): shutil.rmtree(work)
work.mkdir(); (work/'LEFT').mkdir(); (work/'RIGHT').mkdir()
shutil.copy2(base/'UITEST.EXE',work/'UITEST.EXE')
shutil.copy2(root/'tests/fixtures/arj/METHOD1.ARJ',work/'LEFT/PACK.BIN')
keys=[0x5000,21,13,21,13]+[ord('S')]*len(arj_manifest)+[0x4400]
(work/'KEYS.TXT').write_text('\n'.join(f'{k:x}' for k in keys))
dos(work,[r'UITEST /vga D:\LEFT D:\RIGHT'],'vgaonly')
for name,info in arj_manifest.items():
    assert hashlib.sha256((work/'RIGHT'/name).read_bytes()).hexdigest()==info['sha256'],name
assert (work/'RIGHT/SUB/EMPTY').is_dir()
assert not list((work/'RIGHT').rglob('*.TMP')) and not list((work/'RIGHT').rglob('*.BAK'))
assert list(work.glob('P*.BIN')),'no ARJ progress captured'
print('PASS: VGA Ctrl-U ARJ format detection, inactive pane, skip prompts and progress',flush=True)
