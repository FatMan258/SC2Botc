"""Streaming stack-based lexical analyzer for StarCraft II Galaxy scripts."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Optional

# Keyword -> parser token ID mapping for Galaxy
KEYWORDS: dict[str, int] = {
    "else": 279,
    "abilcmd": 280,
    "actor": 281,
    "actorscope": 282,
    "aifilter": 283,
    "arrayref": 284,
    "bank": 285,
    "bitmask": 286,
    "bool": 287,
    "byte": 288,
    "camerainfo": 289,
    "char": 290,
    "color": 291,
    "const": 292,
    "datetime": 293,
    "doodad": 294,
    "effecthistory": 295,
    "fixed": 296,
    "funcref": 297,
    "generichandle": 298,
    "handle": 299,
    "int": 300,
    "marker": 301,
    "order": 302,
    "playergroup": 303,
    "point": 304,
    "region": 305,
    "revealer": 306,
    "sound": 307,
    "soundlink": 308,
    "string": 309,
    "structref": 310,
    "text": 311,
    "timer": 312,
    "transmissionsource": 313,
    "trigger": 314,
    "unit": 315,
    "unitfilter": 316,
    "unitgroup": 317,
    "unitref": 318,
    "wave": 319,
    "waveinfo": 320,
    "wavetarget": 321,
    "void": 322,
    "true": 323,
    "false": 324,
    "null": 325,
    "nullref": 326,
    "struct": 327,
    "typedef": 328,
    "break": 329,
    "continue": 330,
    "default": 331,
    "do": 332,
    "for": 333,
    "if": 334,
    "include": 335,
    "native": 336,
    "return": 337,
    "static": 338,
    "while": 339,
    "breakpoint": 340,
}

# Reserved C/C++ keywords explicitly rejected by Galaxy with dedicated error codes
FORBIDDEN_KEYWORDS: dict[str, str] = {
    "signed": "e_unexpectedSign",
    "unsigned": "e_unexpectedSign",
    "goto": "e_unexpectedGoto",
    "new": "e_unexpectedNew",
    "switch": "e_unexpectedSwitch",
}

# Multi-character operators and their parser token IDs
OPS_3: dict[str, int] = {
    ">>=": 341,
    "<<=": 342,
}

OPS_2: dict[str, int] = {
    "+=": 343,
    "-=": 344,
    "*=": 345,
    "/=": 346,
    "%=": 347,
    "&=": 348,
    "^=": 349,
    "|=": 350,
    ">>": 277,
    "<<": 276,
    "&&": 271,
    "||": 270,
    "<=": 275,
    ">=": 274,
    "==": 273,
    "!=": 272,
}

# Escape sequence table for string and character literals
ESCAPE_CHARS: dict[str, int] = {
    '"': 34,
    "'": 39,
    "?": 63,
    "\\": 92,
    "a": 7,
    "b": 8,
    "f": 12,
    "n": 10,
    "r": 13,
    "t": 9,
    "v": 11,
}

# ASCII character classification helpers matching Galaxy lexer rules
def _is_ascii_alpha(ch: str) -> bool:
    o = ord(ch)
    return (65 <= o <= 90) or (97 <= o <= 122)


def _is_ascii_digit(ch: str) -> bool:
    o = ord(ch)
    return 48 <= o <= 57


def _is_ascii_alnum(ch: str) -> bool:
    o = ord(ch)
    return (48 <= o <= 57) or (65 <= o <= 90) or (97 <= o <= 122)


def _signed_byte(b: int) -> int:
    return b - 256 if b >= 128 else b


# Token IDs for literals & symbols
TOK_EOF = 0
TOK_INT_LIT = 259
TOK_CHAR_LIT = 260
TOK_FIXED_LIT = 261
TOK_NEW_IDENT = 262
TOK_TYPEDEF_SYM = 263
TOK_GLOBAL_VAR = 264
TOK_LOCAL_VAR = 265
TOK_NATIVE_FUNC = 266
TOK_USER_FUNC = 267
TOK_STRING_LIT = 268
TOK_STRUCT_FIELD = 269


@dataclass
class Token:
    kind: int
    value: object
    text: str
    file: str
    line: int
    col: int


class SourceBuffer:
    def __init__(self, filename: str, text: str) -> None:
        self.filename = filename
        self.text = text
        self.length = len(text)
        self.pos = 0
        self.line = 1
        self.col = 1
        self.lines = text.splitlines()

    def get_line(self, lineno: int) -> Optional[str]:
        if 1 <= lineno <= len(self.lines):
            return self.lines[lineno - 1]
        return None


class GalaxyLexer:
    """
    Stack-based streaming lexer for Galaxy (supports `include` push/pop
    and dynamic symbol-table classification of identifiers on every token!).
    """

    def __init__(
        self,
        classify_ident: Callable[[str, str, int, int], tuple[int, object]],
        report_error: Callable[[str, str, int, int, Optional[str], str], None],
    ) -> None:
        self._stack: list[SourceBuffer] = []
        self._source_lines: dict[str, list[str]] = {}
        self._classify_ident = classify_ident
        self._report = report_error
        self.last_token: Optional[Token] = None
        self.token_count: int = 0

    def push_source(self, filename: str, text: str) -> None:
        # Strip UTF-8 BOM if present
        if text.startswith("\ufeff"):
            text = text[1:]
        buf = SourceBuffer(filename, text)
        self._stack.append(buf)
        self._source_lines[filename] = buf.lines

    @property
    def current(self) -> Optional[SourceBuffer]:
        return self._stack[-1] if self._stack else None

    def current_loc(self) -> tuple[str, int, int]:
        if self.last_token is not None:
            return self.last_token.file, self.last_token.line, self.last_token.col
        if self._stack:
            b = self._stack[-1]
            return b.filename, b.line, b.col
        return "<input>", 1, 1

    def get_source_line(self, filename: str, lineno: int) -> Optional[str]:
        for buf in reversed(self._stack):
            if buf.filename == filename:
                return buf.get_line(lineno)
        lines = self._source_lines.get(filename)
        if lines is not None and 1 <= lineno <= len(lines):
            return lines[lineno - 1]
        return None

    def peek_next_non_ws(self) -> str:
        if not self._stack:
            return ""
        buf = self._stack[-1]
        pos = buf.pos
        n = buf.length
        text = buf.text
        while pos < n:
            if text[pos] in " \t\r\n\f\v":
                pos += 1
            elif text.startswith("//", pos):
                newline = text.find("\n", pos + 2)
                pos = n if newline < 0 else newline + 1
            else:
                break
        return text[pos] if pos < n else ""

    def _emit(self, kind: int, value: object, text: str, buf: SourceBuffer, line: int, col: int) -> Token:
        tok = Token(kind, value, text, buf.filename, line, col)
        self.last_token = tok
        self.token_count += 1
        return tok

    def next_token(self) -> Token:
        while self._stack:
            buf = self._stack[-1]
            text = buf.text
            n = buf.length
            pos = buf.pos

            # Skip whitespace and // comments
            while pos < n:
                ch = text[pos]
                if ch in " \t\r\f\v":
                    pos += 1
                    buf.col += 1
                elif ch == "\n":
                    pos += 1
                    buf.line += 1
                    buf.col = 1
                elif ch == "/" and pos + 1 < n and text[pos + 1] == "/":
                    pos += 2
                    buf.col += 2
                    while pos < n and text[pos] != "\n":
                        pos += 1
                        buf.col += 1
                else:
                    break

            buf.pos = pos
            if pos >= n:
                # Reached EOF of current buffer; pop if included file
                if len(self._stack) > 1:
                    self._stack.pop()
                    continue
                return self._emit(TOK_EOF, None, "", buf, buf.line, buf.col)

            start_line, start_col = buf.line, buf.col
            ch = text[pos]

            # C-style block comment /* -> e_unexpectedComment (Flex case 0x61)
            if ch == "/" and pos + 1 < n and text[pos + 1] == "*":
                self._report("e_unexpectedComment", buf.filename, start_line, start_col, "/*", "error")
                pos += 2
                buf.col += 2
                # Skip through closing */ if present so we don't emit cascading syntax errors
                while pos < n:
                    if text[pos] == "*" and pos + 1 < n and text[pos + 1] == "/":
                        pos += 2
                        buf.col += 2
                        break
                    if text[pos] == "\n":
                        buf.line += 1
                        buf.col = 1
                    else:
                        buf.col += 1
                    pos += 1
                buf.pos = pos
                continue

            # Preprocessor directive # -> e_unexpectedDirective (Flex case 0x60)
            if ch == "#":
                end = pos + 1
                while end < n and text[end] != "\n":
                    end += 1
                self._report(
                    "e_unexpectedDirective",
                    buf.filename,
                    start_line,
                    start_col,
                    text[pos:end].strip(),
                    "error",
                )
                buf.col += end - pos
                buf.pos = end
                continue

            # ++ and -- -> e_unexpectedOperator (Flex cases 0x5E, 0x5F)
            if (ch == "+" and pos + 1 < n and text[pos + 1] == "+") or (
                ch == "-" and pos + 1 < n and text[pos + 1] == "-"
            ):
                op = text[pos : pos + 2]
                self._report("e_unexpectedOperator", buf.filename, start_line, start_col, op, "error")
                buf.pos = pos + 2
                buf.col += 2
                continue

            # Identifiers & Keywords: Galaxy identifier rule [A-Za-z](?:[A-Za-z0-9_]*[A-Za-z0-9])?
            # Leading '_' enters Flex state 41 -> rule 98 (single-char ASCII 95 -> yytranslate[95]=2 syntax error).
            # Trailing '_' enters non-accepting state 77 -> Flex rolls back before trailing '_' so '_' is emitted separately.
            if _is_ascii_alpha(ch):
                end = pos + 1
                while end < n and (_is_ascii_alnum(text[end]) or text[end] == "_"):
                    end += 1
                while end > pos + 1 and text[end - 1] == "_":
                    end -= 1
                word = text[pos:end]
                buf.pos = end
                buf.col += end - pos

                if word in FORBIDDEN_KEYWORDS:
                    self._report(FORBIDDEN_KEYWORDS[word], buf.filename, start_line, start_col, word, "error")
                    continue

                if word in KEYWORDS:
                    return self._emit(KEYWORDS[word], word, word, buf, start_line, start_col)

                if len(word) > 255:
                    self._report("e_identiferTruncated", buf.filename, start_line, start_col, word[:40] + "...", "warning")
                    word = word[:255]

                tok_kind, sym_val = self._classify_ident(word, buf.filename, start_line, start_col)
                return self._emit(tok_kind, sym_val, word, buf, start_line, start_col)

            # Numbers: hex (0x...), fixed (digits.digits or .digits), octal (0...), decimal
            if _is_ascii_digit(ch) or (ch == "." and pos + 1 < n and _is_ascii_digit(text[pos + 1])):
                return self._lex_number(buf, start_line, start_col)

            # String literal "..."
            if ch == '"':
                return self._lex_string(buf, start_line, start_col)

            # Char literal '...' or 4-char FourCC int literal 'Terr'
            if ch == "'":
                return self._lex_char(buf, start_line, start_col)

            # 3-char operators (>>=, <<=)
            if pos + 3 <= n and text[pos : pos + 3] in OPS_3:
                op = text[pos : pos + 3]
                buf.pos = pos + 3
                buf.col += 3
                return self._emit(OPS_3[op], op, op, buf, start_line, start_col)

            # 2-char operators
            if pos + 2 <= n and text[pos : pos + 2] in OPS_2:
                op = text[pos : pos + 2]
                buf.pos = pos + 2
                buf.col += 2
                return self._emit(OPS_2[op], op, op, buf, start_line, start_col)

            # Single-character punctuation/operator (Flex case 0x62)
            buf.pos = pos + 1
            buf.col += 1
            oc = ord(ch)
            if oc < 128:
                return self._emit(oc, ch, ch, buf, start_line, start_col)
            self._report("e_illegalCharacter", buf.filename, start_line, start_col, repr(ch), "error")
            continue

        return Token(TOK_EOF, None, "", "<input>", 1, 1)

    def _lex_number(self, buf: SourceBuffer, start_line: int, start_col: int) -> Token:
        text = buf.text
        n = buf.length
        pos = buf.pos

        # Hex: 0x[0-9a-fA-F]+ (Flex case 0x45)
        if text[pos] == "0" and pos + 1 < n and text[pos + 1] in "xX":
            end = pos + 2
            while end < n and text[end] in "0123456789abcdefABCDEF":
                end += 1
            raw = text[pos:end]
            buf.pos = end
            buf.col += end - pos
            if end == pos + 2:
                self._report("e_illegalCharacter", buf.filename, start_line, start_col, raw, "error")
                return self._emit(TOK_INT_LIT, 0, raw, buf, start_line, start_col)
            val = int(raw[2:], 16)
            if val > 0x7FFFFFFF:
                self._report("e_numericOverflow", buf.filename, start_line, start_col, raw, "error")
                val &= 0x7FFFFFFF
            return self._emit(TOK_INT_LIT, val, raw, buf, start_line, start_col)

        # Scan digits + optional decimal point -> fixed vs int
        end = pos
        has_dot = False
        if text[end] == ".":
            has_dot = True
            end += 1
            while end < n and _is_ascii_digit(text[end]):
                end += 1
        else:
            while end < n and _is_ascii_digit(text[end]):
                end += 1
            if end < n and text[end] == ".":
                has_dot = True
                end += 1
                while end < n and _is_ascii_digit(text[end]):
                    end += 1

        raw = text[pos:end]
        buf.pos = end
        buf.col += end - pos

        if has_dot:
            # The editor rounds the first 12 decimal places to 20.12 fixed-point.
            whole, fraction = raw.split(".")
            decimal_scale = 10**12
            fraction_value = int(fraction[:12].ljust(12, "0"))
            fraction_bits = (fraction_value * 4096 + decimal_scale // 2) // decimal_scale

            # Only 20 integer bits survive the shift into the final 32-bit word.
            whole_value = 0
            for digit in whole:
                whole_value = (whole_value * 10 + int(digit)) & 0xFFFFF
            fixed_bits = ((whole_value << 12) + fraction_bits) & 0xFFFFFFFF
            if fixed_bits >= 0x80000000:
                fixed_bits -= 0x100000000
            return self._emit(TOK_FIXED_LIT, fixed_bits, raw, buf, start_line, start_col)

        # Octal: starts with '0' and len > 1 (Flex case 0x47)
        if raw.startswith("0") and len(raw) > 1:
            val = 0
            for c in raw[1:]:
                if c not in "01234567":
                    self._report("e_illegalOctal", buf.filename, start_line, start_col, raw, "error")
                    return self._emit(TOK_INT_LIT, val, raw, buf, start_line, start_col)
                val = val * 8 + (ord(c) - 48)
                if val >= 0x7FFFFFFF:
                    self._report("e_numericOverflow", buf.filename, start_line, start_col, raw, "error")
                    return self._emit(TOK_INT_LIT, val & 0x7FFFFFFF, raw, buf, start_line, start_col)
            return self._emit(TOK_INT_LIT, val, raw, buf, start_line, start_col)

        # Decimal integer (Flex case 0x46)
        val = int(raw, 10)
        if val > 0x7FFFFFFF:
            self._report("e_numericOverflow", buf.filename, start_line, start_col, raw, "error")
            val &= 0x7FFFFFFF
        return self._emit(TOK_INT_LIT, val, raw, buf, start_line, start_col)

    def _lex_string(self, buf: SourceBuffer, start_line: int, start_col: int) -> Token:
        """Scan and validate a double-quoted Galaxy string literal."""
        text = buf.text
        n = buf.length
        pos = buf.pos + 1
        out_chars: list[str] = []
        closed = False
        while pos < n:
            ch = text[pos]
            if ch in ("\n", "\r"):
                self._report("e_newlineConst", buf.filename, start_line, start_col, None, "error")
                break
            if ch == '"':
                pos += 1
                closed = True
                break
            if ch == "\\":
                pos += 1
                if pos >= n or text[pos] in ("\n", "\r"):
                    self._report("e_newlineConst", buf.filename, start_line, start_col, None, "error")
                    break
                esc = text[pos]
                if esc == "x":
                    pos += 1
                    # With no hex digits the editor emits a single zero byte.
                    hval = 0
                    while pos < n and text[pos] in "0123456789abcdefABCDEF":
                        hval = hval * 16 + int(text[pos], 16)
                        pos += 1
                        if hval > 0xFF:
                            self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, "\\x...", "error")
                            break
                    out_chars.append(chr(hval & 0xFF))
                elif "0" <= esc <= "9":
                    oval = 0
                    while pos < n and "0" <= text[pos] <= "9":
                        if text[pos] in ("8", "9"):
                            self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, "\\" + text[pos], "error")
                            pos += 1
                            break
                        oval = oval * 8 + (ord(text[pos]) - 48)
                        pos += 1
                        if oval > 0xFF:
                            self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, None, "error")
                            break
                    out_chars.append(chr(oval & 0xFF))
                elif esc in ESCAPE_CHARS:
                    out_chars.append(chr(ESCAPE_CHARS[esc]))
                    pos += 1
                else:
                    self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, "\\" + esc, "error")
                    out_chars.append(esc)
                    pos += 1
            else:
                out_chars.append(ch)
                pos += 1

        if not closed and (pos >= n):
            self._report("e_newlineConst", buf.filename, start_line, start_col, "unterminated string", "error")

        raw = text[buf.pos : pos]
        buf.col += pos - buf.pos
        buf.pos = pos
        return self._emit(TOK_STRING_LIT, "".join(out_chars), raw, buf, start_line, start_col)

    def _lex_char(self, buf: SourceBuffer, start_line: int, start_col: int) -> Token:
        """Scan a character literal or 4-character FourCC integer literal (e.g. 'Terr')."""
        text = buf.text
        n = buf.length
        start = buf.pos
        pos = start + 1
        while pos < n:
            ch = text[pos]
            if ch in ("\n", "\r"):
                self._report("e_newlineConst", buf.filename, start_line, start_col, None, "error")
                buf.col += pos - start
                buf.pos = pos
                return self._emit(TOK_CHAR_LIT, 0, text[start:pos], buf, start_line, start_col)
            if ch == "\\" and pos + 1 < n and text[pos + 1] not in ("\n", "\r"):
                pos += 2
                continue
            if ch == "'":
                pos += 1
                break
            pos += 1

        raw = text[start:pos]
        buf.col += pos - start
        buf.pos = pos

        if len(raw) < 2 or not raw.endswith("'"):
            self._report("e_newlineConst", buf.filename, start_line, start_col, raw, "error")
            return self._emit(TOK_CHAR_LIT, 0, raw, buf, start_line, start_col)

        # FourCC rule: 6 raw bytes (quotes + 4 bytes) yield TOK_INT_LIT before escape decoding:
        # Checked by raw UTF-8 byte length BEFORE backslash escape handling!
        # Any 6-byte single-quoted literal (e.g. 'Terr' AND '\x41') becomes a 32-bit int token (259).
        raw_bytes = raw.encode("utf-8")
        if len(raw_bytes) == 6:
            b1 = _signed_byte(raw_bytes[1])
            b2 = _signed_byte(raw_bytes[2])
            b3 = _signed_byte(raw_bytes[3])
            b4 = _signed_byte(raw_bytes[4])
            val = (((((b1 << 8) + b2) << 8) + b3) << 8) + b4
            val = ((val + 0x80000000) & 0xFFFFFFFF) - 0x80000000
            return self._emit(TOK_INT_LIT, val, raw, buf, start_line, start_col)

        inner_bytes = raw_bytes[1:-1]
        inner = raw[1:-1]
        if not inner_bytes:
            self._report("e_illegalCharacter", buf.filename, start_line, start_col, raw, "error")
            return self._emit(TOK_CHAR_LIT, 0, raw, buf, start_line, start_col)

        if inner_bytes[0] == 92:  # '\\'
            if len(inner_bytes) >= 2 and inner_bytes[1] == 120:  # 'x'
                hex_part = inner[2:]
                if not hex_part or not all(c in "0123456789abcdefABCDEF" for c in hex_part):
                    self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, raw, "error")
                    return self._emit(TOK_CHAR_LIT, 0, raw, buf, start_line, start_col)
                val = int(hex_part, 16)
                if val > 0xFF:
                    self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, raw, "error")
                return self._emit(TOK_CHAR_LIT, val & 0xFF, raw, buf, start_line, start_col)
            elif len(inner_bytes) >= 2 and 48 <= inner_bytes[1] <= 57:  # '0'..'9'
                oct_part = inner[1:]
                if not all(c in "01234567" for c in oct_part):
                    self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, raw, "error")
                    return self._emit(TOK_CHAR_LIT, 0, raw, buf, start_line, start_col)
                val = int(oct_part, 8)
                if val > 0xFF:
                    self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, raw, "error")
                return self._emit(TOK_CHAR_LIT, val & 0xFF, raw, buf, start_line, start_col)
            elif len(inner_bytes) == 2 and inner[1] in ESCAPE_CHARS:
                return self._emit(TOK_CHAR_LIT, ESCAPE_CHARS[inner[1]], raw, buf, start_line, start_col)
            else:
                self._report("e_illegalEscapeSeq", buf.filename, start_line, start_col, raw, "error")
                return self._emit(TOK_CHAR_LIT, 0, raw, buf, start_line, start_col)

        if len(inner_bytes) != 1:
            self._report("e_illegalCharacter", buf.filename, start_line, start_col, raw, "error")
            return self._emit(TOK_CHAR_LIT, inner_bytes[0], raw, buf, start_line, start_col)

        return self._emit(TOK_CHAR_LIT, inner_bytes[0], raw, buf, start_line, start_col)
