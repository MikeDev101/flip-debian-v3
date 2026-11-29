"""Real-keypad Calculator acceptance. Synthetic readouts only; root runs after GUI deployment."""
import hashlib
import pathlib
import os
import re
import sys
import time
from PIL import ImageOps
sys.path.insert(0, str(next(p for p in pathlib.Path(__file__).resolve().parents if (p/'tools/acceptance/phone-journey/journey.py').is_file())/'tools/acceptance/phone-journey'))
import journey as j
from journeys import sms_power_cut as owned

D = j.digit
ROWS = ((40, 68), (68, 96), (96, 124))

def keys(text):
    pad = {'+': j.DOWN, '-': j.UP, '/': j.LEFT, '*': j.RIGHT, '.': j.STAR, 'n': j.HASH, '=': j.OK}
    return ','.join(f'{pad[c] if c in pad else D(c)}:300' for c in text)

def number_seen(text, expected):
    # A crop's OCR may separate thousands with spaces rather than commas. Decimal points and signs stay exact.
    parts = [re.escape(part).replace(r'\ ', r'\s*') for part in j.normal(expected).split(',')]
    pattern = '[, ]'.join(parts)
    return re.search(r'(?<![\w.,+\-])' + pattern + r'(?![\w.,])', text, re.I) is not None

def geometry(image, occupied):
    """Guard line count, fixed readout rows and inset. Not a complete font/glyph-fit oracle."""
    if image.size != (240, 320):
        raise j.JourneyError('Calculator framebuffer dimensions changed')
    grey = image.convert('L')
    bands = [(a+40, b+40) for a,b in j.text_lines(grey.crop((0,40,240,128)), most=20, sample_step=1, min_marks=1)]
    if len(bands) != occupied or any(not (ROWS[n][0] <= a <= b < ROWS[n][1]) for n,(a,b) in enumerate(bands)):
        raise j.JourneyError('Calculator readouts wrapped, moved, disappeared or gained an extra line')
    pixels = grey.load()
    for a,b in bands:
        for y in range(a,b+1):
            values = [pixels[x,y] for x in range(240)]
            shade = sorted(values)[120]
            if any(abs(pixels[x,y]-shade)>70 for x in list(range(16))+list(range(224,240))):
                raise j.JourneyError('Calculator readout escaped its horizontal inset')
    return bands

def number_field(image, index):
    top, bottom = ROWS[index]
    field = image.crop((12, top, 228, bottom))
    if index != 1:
        return field
    # The second line has one binary operator before the number. Isolate that glyph by its
    # column projection; OCR commonly calls a division glyph '+' and joins it to a lone digit.
    # Keep the following unary minus intact. Operator identity still needs full-frame review.
    grey = field.convert('L')
    pixels = grey.load()
    columns = set()
    for y in range(grey.height):
        row = [pixels[x, y] for x in range(grey.width)]
        shade = sorted(row)[len(row) // 2]
        columns.update(x for x, value in enumerate(row) if abs(value - shade) > 70)
    if not columns:
        raise j.JourneyError('Calculator operator/operand field is empty')
    last = min(columns)
    while last + 1 in columns:
        last += 1
    if not any(x > last for x in columns):
        raise j.JourneyError('Calculator operator and operand are not separate glyphs')
    return field.crop((last + 1, 0, field.width, field.height))

def numeric_text(field):
    """Read complete numeric ink in a bounded field, independent of the expected value.

    Tight foreground bounds keep a sparse result such as '= 1' from being treated as an empty wide line.
    No glyph substitutions, whitelist, numeric guessing or change to the original-frame geometry checks.
    """
    if not 0 < field.width <= 216 or not 0 < field.height <= 28:
        raise j.JourneyError('Calculator numeric field dimensions changed')
    grey = field.convert('L')
    background = sorted(grey.tobytes())[grey.width * grey.height // 2]
    mask = grey.point(lambda value: 0 if abs(value - background) > 70 else 255)
    bounds = ImageOps.invert(mask).getbbox()
    if bounds is None:
        raise j.JourneyError('Calculator numeric field is empty')
    return j.read(ImageOps.expand(mask.crop(bounds), border=12, fill=255))

def check_frame(image, expected):
    bands = geometry(image, len(expected))
    for index,want in enumerate(expected):
        text = numeric_text(number_field(image, index))
        if not number_seen(text,want):
            raise j.JourneyError(f'Calculator readout {index+1} did not show its expected synthetic value')
    return bands

def shot(phone, theme, label, values):
    phone.expect('Calculator', 'Clear All')
    image = phone.screen()
    bands = check_frame(image, values)
    if (j.page_shade(image)<110) != (theme=='dark'):
        raise j.JourneyError('Calculator appearance differs from the admitted theme')
    phone.calculator_receipt['frames'].append({'label':theme+'-'+label,'expected':values,'bands':bands,
                                              'sha256':hashlib.sha256(phone.last.read_bytes()).hexdigest()})
    phone.publish(theme+'-'+label, 'Calculator: '+label.replace('-', ' ')+' ('+theme+'); synthetic keypad input')

def appearance(phone, wanted):
    # A choice control highlights its current value; its descriptive label is outside that object.
    held = phone.setting('theme')
    if held is None or held[1] not in (b'light\n', b'dark\n'):
        raise j.JourneyError('Appearance value is not a canonical light/dark choice; no UI keys sent')
    current_caption = held[1].decode().strip().capitalize()
    phone.open_app('Settings')
    phone.expect('Settings'); phone.focus_option('Display', limit=16)
    phone.keys(f'{j.OK}:1400');phone.expect('Display','Brightness','Appearance')
    phone.keys(f'{j.DOWN}:350,{j.DOWN}:500');phone.expect_focus(current_caption)
    phone.keys(f'{j.OK}:700,{j.UP}:350') # clamp at Light; no dependence on previously selected row
    phone.expect_focus('Light')
    if wanted=='dark':
        phone.keys(f'{j.DOWN}:350');phone.expect_focus('Dark')
    phone.keys(f'{j.OK}:1200')
    held=phone.setting('theme')
    if held is None or held[1] != (wanted+'\n').encode():
        raise j.JourneyError('Appearance choice was not saved as expected')
    phone.expect('Display',wanted)
    if (j.page_shade(phone.screen())<110)!=(wanted=='dark'):
        raise j.JourneyError('Appearance changed on disk but not on screen')

def exercise(phone, theme):
    phone.open_app('Calculator');phone.expect('Calculator','Clear All','Back')
    shot(phone,theme,'empty',['0'])
    # Both longest operands retained before Equals; division has a separately distinguishable small result.
    for operator,label in [('/', 'divide'),('*','multiply')]:
        phone.keys(f'{j.LEFT_SOFT}:400,'+keys('9999999999n'+operator+'9999999999n'))
        shot(phone,theme,'max-negative-'+label,['-9,999,999,999','-9,999,999,999'])
        phone.keys(keys('='))
        if operator=='/':shot(phone,theme,'max-divide-result',['-9,999,999,999','-9,999,999,999','= 1'])
        else:
            # Exact small integer multiplication avoids deriving an oracle from the implementation formatter.
            phone.keys(f'{j.LEFT_SOFT}:400,'+keys('9999999999n*1='))
            shot(phone,theme,'max-negative-result',['-9,999,999,999','1','= -9,999,999,999'])
    for typed,shown,label in [('12+30=','= 42','sum'),('7/2=','= 3.5','fraction'),
                              ('1/3=','= 0.333333333','third'),('1/0=','= Error','error'),
                              ('20*3-15=','= 45','chain'),('1.5+2.25=','= 3.75','decimal')]:
        phone.keys(f'{j.LEFT_SOFT}:400,'+keys(typed));phone.expect(shown)
        # Keep result verification isolated from either operand. Expected operand text comes from the input.
        a,b={'sum':('12','30'),'fraction':('7','2'),'third':('1','3'),'error':('1','0'),'chain':('60','15'),'decimal':('1.5','2.25')}[label]
        shot(phone,theme,label,[a,b,shown])
    phone.keys(f'{j.LEFT_SOFT}:400,'+keys('123456789012'))
    shot(phone,theme,'digit-limit',['1,234,567,890'])
    phone.keys(f'{j.LEFT_SOFT}:400,'+keys('58n'))
    shot(phone,theme,'sign',['-58'])
    phone.keys(f'{j.HASH}:350');shot(phone,theme,'sign-restored',['58'])
    phone.keys(f'{j.LEFT_SOFT}:400,'+keys('12+37')+f',{j.RIGHT_SOFT}:350,{j.RIGHT_SOFT}:350,{j.RIGHT_SOFT}:350')
    shot(phone,theme,'erase-operand',['12']);phone.expect('Erase')
    phone.keys(f'{j.RIGHT_SOFT}:350,{j.RIGHT_SOFT}:500');phone.expect('Back',absent=('Erase',))
    shot(phone,theme,'cleared',['0'])
    phone.keys(f'{j.RIGHT_SOFT}:1000');phone.expect('Menu',absent=('Clear All',))

def calls_idle(phone):
    if owned.call_state(phone) != 'IDLE':
        raise j.JourneyError('Radio is not proven idle; no UI restoration keys sent')


def gui_identity(phone):
    command = ('cat /proc/sys/kernel/random/boot_id; p=$(pidof flip-ui); '
               'test "${p#* }" = "$p" && test -n "$p" && '
               'sha256sum /proc/$p/exe && awk \'{print $22}\' /proc/$p/stat')
    held = phone.ssh(command).splitlines()
    if len(held) != 3 or not re.fullmatch('[a-f0-9-]{36}', held[0]) or \
            not re.fullmatch(r'[a-f0-9]{64}  /proc/[0-9]+/exe', held[1]) or not held[2].isdigit():
        raise j.JourneyError('Installed GUI identity was unavailable')
    return held


def run(phone):
    expected = getattr(phone, 'expected_gui_sha256', None) or os.environ.get('FLIP_JOURNEY_GUI_SHA256')
    if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected):
        raise j.JourneyError('Calculator requires an explicit expected GUI digest; no setting changed')
    baseline = phone.setting('theme')
    if baseline is None or baseline[1] not in (b'light\n', b'dark\n'):
        raise j.JourneyError('Appearance is not a canonical regular light/dark preference; no setting changed')
    original = baseline[1].decode().strip()
    identity = gui_identity(phone)
    if identity[1].split()[0] != expected:
        raise j.JourneyError('Installed GUI does not match the acceptance target; no setting changed')
    phone.calculator_receipt = {'schema': 2, 'boot_id': identity[0], 'gui_sha256': expected,
        'gui_start_time': identity[2], 'theme_before': original,
        'theme_preference_sha256': hashlib.sha256(baseline[1]).hexdigest(),
        'theme_mode': baseline[0], 'theme_owner': baseline[2], 'frames': [], 'restored': False,
        'preference_restored': False, 'runtime_appearance': 'unconfirmed',
        'scope': 'actual keypad/framebuffer; OCR/geometry partial; private full-frame review required'}
    problem = None
    failures = []
    def note(stage, error):
        failures.append({'stage': stage, 'type': type(error).__name__, 'message': str(error),
                         'returncode': getattr(error, 'returncode', None)})
    try:
        for theme in (original, 'dark' if original == 'light' else 'light'):
            calls_idle(phone)
            appearance(phone, theme)
            calls_idle(phone)
            exercise(phone, theme)
    except BaseException as error:
        problem = error
        phone.calculator_receipt['original_error'] = {'type': type(error).__name__, 'message': str(error)}
    finally:
        # Every finalizer is independent. A failed UI action never skips the exact durable file restore.
        try:
            if gui_identity(phone) != identity:
                raise j.JourneyError('GUI identity changed; runtime restoration not attempted')
            # Do not press Home over an unexpected call, composer or unrelated application.
            calls_idle(phone)
            title = j.normal(j.read(phone.screen().crop((0, 0, 240, 40))))
            known = ('Calculator', 'Settings', 'Display', 'Appearance') + (('Menu',) if problem is None else ())
            if not any(j.shows(title, name) for name in known):
                raise j.JourneyError('Unexpected foreground; runtime restoration not attempted')
            appearance(phone, original)
            phone.calculator_receipt['runtime_appearance'] = 'verified'
        except BaseException as error:
            note('runtime appearance', error)
        raw_ok = False
        try:
            phone.setting_put('theme', baseline)
            raw_ok = True
        except BaseException as error:
            note('preference publication', error)
        try:
            matches = phone.setting('theme') == baseline
            phone.calculator_receipt['preference_matches_snapshot'] = matches
            if not matches: raise j.JourneyError('Appearance snapshot was not restored')
            phone.calculator_receipt['preference_restored'] = raw_ok
        except BaseException as error:
            note('preference verification', error)
        try:
            if gui_identity(phone) != identity:
                raise j.JourneyError('GUI/boot identity changed during Calculator acceptance')
        except BaseException as error:
            note('GUI identity verification', error)
        phone.calculator_receipt['restoration_errors'] = failures
        phone.calculator_receipt['restored'] = not failures
    if failures:
        error = j.JourneyError('Calculator restoration is incomplete; private receipt retains every failure')
        if problem is not None: raise error from problem
        raise error
    if problem is not None: raise problem
    phone.steps.append('Calculator: both appearances; exact original preference and runtime appearance restored')
