# morse.py
# Morse code lookup tables + timing constants shared by normal and Blind Morse mode.

MORSE_TABLE = {
    'A': '.-',    'B': '-...',  'C': '-.-.',  'D': '-..',   'E': '.',
    'F': '..-.',  'G': '--.',   'H': '....',  'I': '..',    'J': '.---',
    'K': '-.-',   'L': '.-..',  'M': '--',    'N': '-.',    'O': '---',
    'P': '.--.',  'Q': '--.-',  'R': '.-.',   'S': '...',   'T': '-',
    'U': '..-',   'V': '...-',  'W': '.--',   'X': '-..-',  'Y': '-.--',
    'Z': '--..',
    '0': '-----', '1': '.----', '2': '..---', '3': '...--', '4': '....-',
    '5': '.....', '6': '-....', '7': '--...', '8': '---..', '9': '----.',
}

# Reverse lookup: code string -> character
CODE_TO_CHAR = {v: k for k, v in MORSE_TABLE.items()}


def encode(text):
    """Convert plain text to a space-separated morse string. Unknown chars skipped."""
    words = text.upper().split(' ')
    encoded_words = []
    for word in words:
        letters = [MORSE_TABLE[c] for c in word if c in MORSE_TABLE]
        encoded_words.append(' '.join(letters))
    return ' / '.join(encoded_words)


def decode_symbol(symbol):
    """Convert a single dot/dash string (e.g. '-..') into a character, or '?' if unknown."""
    return CODE_TO_CHAR.get(symbol, '?')


# --- Buzzer timing (milliseconds) ---
# Matches the project's Blind Morse Mode feedback table: short high beep for a
# dot, long low beep for a dash. Used for BOTH sighted Morse compose and
# Blind Morse mode so the feel is identical either way.
DOT_MS = 100           # short high-pitched beep = dot
DASH_MS = 300          # long low-pitched beep = dash
DOT_FREQ = 1200        # Hz tone for a dot
DASH_FREQ = 600        # Hz tone for a dash (lower pitch, easy to tell apart by ear)
SELECT_FREQ = 1500     # Hz tone for "letter decoded" (SELECT/encoder click) -
                       # deliberately different from CONFIRM_FREQ below so a
                       # per-letter decode never sounds like "message sent"
CONFIRM_FREQ = 1800    # Hz tone used for transmit-start / successful send
READY_FREQ = 1000      # Hz tone used to confirm "ready to enter morse code"
ERROR_FREQ = 300       # Hz tone used for ALL error scenarios (kept identical on
                       # purpose so the user can recognise "something's wrong"
                       # by sound alone, regardless of which error it is)

# SOS emergency buzzer/LED pattern in Morse: ... --- ...
SOS_PATTERN = MORSE_TABLE['S'] + ' ' + MORSE_TABLE['O'] + ' ' + MORSE_TABLE['S']
