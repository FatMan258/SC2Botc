"""
Standalone StarCraft II Galaxy Script compiler front-end:
- LALR(1) parser state machine driven by tables.json
- Contextual error diagnostics (all 105 compile-time error codes)
- Full AST semantic, type, l-value, const, and memory-limit validation
- Built-in registry of 2,874 StarCraft II Galaxy native function signatures
"""
from __future__ import annotations
import json
import operator
import os
from dataclasses import dataclass, field
from typing import Callable, Optional

from .diagnostics import CheckResult, Diagnostic, ERROR_DESCRIPTIONS
from .official import OfficialLibraries
from .lexer import (
    GalaxyLexer,
    TOK_EOF,
    TOK_GLOBAL_VAR,
    TOK_LOCAL_VAR,
    TOK_NATIVE_FUNC,
    TOK_NEW_IDENT,
    TOK_STRUCT_FIELD,
    TOK_TYPEDEF_SYM,
    TOK_USER_FUNC,
    Token,
)
from .typesys import GType, TypeSystem

_TABLES_CACHE: Optional[dict] = None


def load_tables() -> dict:
    global _TABLES_CACHE
    if _TABLES_CACHE is None:
        p = os.path.join(os.path.dirname(__file__), "tables.json")
        with open(p, "r", encoding="utf-8") as f:
            _TABLES_CACHE = json.load(f)
    return _TABLES_CACHE


@dataclass(eq=False)
class Symbol:
    name: str
    kind: int  # 262=new, 263=typedef/struct, 264=global, 265=local/param, 266=native, 267=user_func, 258=field/pending
    gtype: Optional[GType] = None
    const_val: Optional[int] = None
    has_body: bool = False
    is_static: bool = False
    is_external: bool = False
    defined_file: str = ""
    defined_line: int = 0
    unresolved_constant: bool = False


@dataclass
class ExprNode:
    gtype: GType
    is_lvalue: bool = False
    is_const_expr: bool = False
    const_val: Optional[int] = None
    sym: Optional[Symbol] = None
    # The editor allows constant operator nodes as dimensions, including comparisons.
    # Individual literal and variable nodes can impose a narrower type restriction.
    allows_array_dimension: bool = True
    unresolved_constant: bool = False

    def constant_as(self, target: GType) -> Optional[int]:
        value = self.const_val
        if value is not None and target.tag_char() == "3" and self.gtype.tag_char() in ("1", "4"):
            return _signed_int32(value << 12)
        return value


def _signed_int32(value: int) -> int:
    return (value + 0x80000000) % 0x100000000 - 0x80000000


def _fold_arithmetic(op: str, a: int, b: int, fixed_operands: bool) -> Optional[int]:
    if op == "%":
        # The native signed abs(divisor) guard also returns zero for INT_MIN.
        if b == 0 or b == -0x80000000:
            return 0
        remainder = abs(a) % abs(b)
        return -remainder if a < 0 else remainder
    if op == "/":
        if b == 0:
            return None
        numerator = a << 12 if fixed_operands else a
        magnitude = abs(numerator) // abs(b)
        value = -magnitude if (a < 0) != (b < 0) else magnitude
    elif op == "*":
        value = a * b
        if fixed_operands:
            value >>= 12
    elif op == "+":
        value = a + b
    else:
        value = a - b
    return _signed_int32(value)


_CONSTANT_COMPARISONS = {
    236: operator.lt, 237: operator.gt, 243: operator.le, 244: operator.ge,
    245: operator.eq, 246: operator.ne,
}


@dataclass
class StmtNode:
    returns: bool = False          # guaranteed to return on all paths
    terminates: bool = False       # returns / breaks / continues (triggers unreachable warning for following stmt)
    has_unreachable: bool = False


class GalaxyCompiler:
    """Standalone front-end compiler and semantic validator for StarCraft II Galaxy scripts."""

    GLOBAL_MEMORY_LIMIT = 0x1000000  # 16 MB global variable memory limit
    LOCAL_MEMORY_LIMIT = 0x7FFF      # 32,767-byte per-function local frame limit

    def __init__(
        self,
        include_dirs: Optional[list[str]] = None,
        include_resolver: Optional[Callable[[str], Optional[tuple[str, str]]]] = None,
        load_builtin_natives: bool = True,
        strict_includes: bool = False,
        allow_unknown_externs: Optional[bool] = None,
        max_errors: int = 100,
        official: Optional[OfficialLibraries] = None,
        *, standalone_script: bool = False,
    ) -> None:
        self.tables = load_tables()
        self.bison = self.tables["bison"]
        self.id_to_err: dict[int, str] = {int(k): v for k, v in self.tables["errors"].items()}
        self.err_to_id: dict[str, int] = {v: int(k) for k, v in self.tables["errors"].items()}
        self.ts = TypeSystem()

        self.include_dirs = [os.path.abspath(d) for d in include_dirs or [] if d]
        self.include_resolver = include_resolver
        self.official = official
        self.standalone_script = standalone_script
        self._missing_mods = official.unresolved_mods if official else {}
        self._unknown_parents = official.report["unknown_parents"] if official else []
        self._incomplete_mod_graph = bool(self._missing_mods or self._unknown_parents)
        self._official_sources: set[str] = set()
        self.strict_includes = strict_includes
        # None = auto-enable lenient externs only if an include file was missing
        self.allow_unknown_externs = allow_unknown_externs
        self.max_errors = max_errors

        self.errors: list[Diagnostic] = []
        self.warnings: list[Diagnostic] = []
        self._included_files: set[str] = set()
        self._loaded_includes: list[dict[str, object]] = []
        self._missing_includes: list[str] = []
        self._missing_include_details: list[dict[str, object]] = []
        self._stubbed_includes: list[dict[str, str]] = []
        self._external_symbols: set[str] = set()
        self._inferred_externs: dict[str, dict[str, object]] = {}
        self._undeclared_calls: dict[str, tuple[str, int, int]] = {}
        self._unregistered_natives: set[str] = set()
        self._referenced_user_funcs: dict[Symbol, tuple[str, int, int]] = {}
        self._parser_states: list[int] = [0]

        # Symbol tables
        self.globals: dict[str, Symbol] = {}
        self._static_symbols: dict[tuple[str, str], Symbol] = {}
        self.locals: Optional[dict[str, Symbol]] = None
        self.active_struct: Optional[GType] = None        # set during struct decl or after '.'
        self.declaring_struct: Optional[GType] = None     # set only during struct { ... } definition
        self.in_params: bool = False
        self.current_func_ret: Optional[GType] = None
        self.current_func_sym: Optional[Symbol] = None
        self.loop_depth: int = 0
        self.global_mem_bytes: int = 0
        self.local_mem_bytes: int = 0

        # Contextual syntax error code override for pending grammar productions
        self.expected_err_id: int = self.err_to_id["e_syntaxError"]

        # Pre-load built-in StarCraft II Galaxy native function signatures
        self.engine_natives: dict[str, GType] = {}
        if load_builtin_natives:
            for nat in self.tables["natives"]:
                name = nat["name"]
                ret_ch = nat["ret"] or "-"
                ret_t = self.ts.prim(ret_ch)
                param_ts = [self.ts.prim(p) for p in nat["params"]]
                fn_t = self.ts.make_func(ret_t, param_ts, is_native=True)
                self.engine_natives[name] = fn_t
                self.globals[name] = Symbol(name=name, kind=TOK_NATIVE_FUNC, gtype=fn_t)

        self.lexer = GalaxyLexer(self._classify_ident, self._report_lex)

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------
    def _report_lex(self, code: str, filename: str, line: int, col: int, detail: Optional[str], severity: str) -> None:
        self._add_diag(code, filename, line, col, detail=detail, severity=severity)

    def _report_id(self, err_id: int, detail: Optional[str] = None, severity: str = "error") -> None:
        code = self.id_to_err.get(err_id, "e_syntaxError")
        f, l, c = self.lexer.current_loc()
        self._add_diag(code, f, l, c, detail=detail, severity=severity)

    def _report_code(self, code: str, detail: Optional[str] = None, severity: str = "error",
                     category: str = "source") -> None:
        f, l, c = self.lexer.current_loc()
        self._add_diag(code, f, l, c, detail=detail, severity=severity, category=category)

    def _add_diag(
        self,
        code: str,
        filename: str,
        line: int,
        col: int,
        detail: Optional[str] = None,
        severity: str = "error",
        category: str = "source",
        description: Optional[str] = None,
    ) -> None:
        if severity == "error" and len(self.errors) >= self.max_errors:
            return
        msg_en, hint_zh = ERROR_DESCRIPTIONS.get(description or code, (code, ""))
        err_id = self.err_to_id.get(code)
        src_line = self.lexer.get_source_line(filename, line)
        diag = Diagnostic(
            severity=severity,
            code=code,
            code_id=err_id,
            file=filename,
            line=line,
            column=col,
            message=msg_en,
            hint_zh=hint_zh,
            detail=detail,
            reason=description,
            source_line=src_line,
            category=category,
        )
        if severity == "warning":
            self.warnings.append(diag)
        else:
            self.errors.append(diag)

    # ------------------------------------------------------------------
    # Contextual identifier classification (type/typedef/native/const/var/func)
    # ------------------------------------------------------------------
    def _token_has_explicit_action(self, state: int, tok_id: int) -> bool:
        b = self.bison
        yyn = b["yypact"][state]
        if yyn == b["YYPACT_NINF"]:
            return False
        sym = b["yytranslate"][tok_id] if tok_id <= 0x160 else 2
        idx = yyn + sym
        if 0 <= idx <= b["YYLAST"] and b["yycheck"][idx] == sym:
            act = b["yytable"][idx]
            return act != 0 and act != b["YYTABLE_NINF"]
        return False

    def _use_lenient_externs(self) -> bool:
        if self.allow_unknown_externs is not None:
            return self.allow_unknown_externs
        return not self.strict_includes and bool(self._missing_includes or self._incomplete_mod_graph)

    def _can_shift_identifier(self, states: list[int], token: int) -> bool:
        """Probe Bison default reductions without running semantic actions."""
        b = self.bison
        symbol = b["yytranslate"][token]
        stack = states.copy()
        while True:
            state = stack[-1]
            offset = b["yypact"][state]
            index = offset + symbol
            if offset != b["YYPACT_NINF"] and 0 <= index <= b["YYLAST"] and b["yycheck"][index] == symbol:
                action = b["yytable"][index]
                if action >= 0 or action == b["YYTABLE_NINF"]:
                    return action > 0
                rule = -action
            else:
                rule = b["yydefact"][state]
            if not rule:
                return False
            count = b["yyr2"][rule]
            if count:
                del stack[-count:]
            lhs = b["yyr1"][rule] - b["YYNTOKENS"]
            index = b["yypgoto"][lhs] + stack[-1]
            target = b["yydefgoto"][lhs]
            if 0 <= index <= b["YYLAST"] and b["yycheck"][index] == stack[-1]:
                target = b["yytable"][index]
            stack.append(target)

    def _record_inferred_extern(self, name: str, inferred_kind: str, filename: str, line: int, col: int) -> None:
        self._external_symbols.add(name)
        entry = self._inferred_externs.get(name)
        if entry is None:
            self._inferred_externs[name] = {
                "name": name,
                "inferred_kind": inferred_kind,
                "file": filename,
                "line": line,
                "column": col,
                "count": 1,
            }
        else:
            entry["count"] = int(entry["count"]) + 1

    def _classify_ident(self, name: str, filename: str, line: int, col: int) -> tuple[int, object]:
        # 1. If looking up a struct member (after '.' or inside struct { ... }), check active_struct fields
        if self.active_struct is not None:
            if name in self.active_struct.fields:
                ft, _ = self.active_struct.fields[name]
                return TOK_STRUCT_FIELD, Symbol(name=name, kind=TOK_STRUCT_FIELD, gtype=ft)
            # If accessing a field on an external 'any' struct, allow any field name
            if self.active_struct.kind == "any":
                return TOK_STRUCT_FIELD, Symbol(name=name, kind=TOK_STRUCT_FIELD, gtype=self.ts.any_type, is_external=True)

        # 2. Local scope
        if self.locals is not None and name in self.locals:
            sym = self.locals[name]
            return sym.kind, sym

        # 3. File-private declarations precede public globals.
        sym = self._static_symbols.get((filename, name)) or self.globals.get(name)
        if sym is not None:
            return sym.kind, sym

        # 4. In lenient-externs mode (e.g. missing TriggerLibs/custom libs), disambiguate via Bison state!
        # Even with strict gates, recover through an unresolved reference after a missing
        # include so that independent errors in the rest of the function are still checked.
        state = self._parser_states[-1]
        if (self._missing_includes or self._incomplete_mod_graph or self.allow_unknown_externs) and not self._token_has_explicit_action(state, TOK_NEW_IDENT):
            nxt = self.lexer.peek_next_non_ws()
            # A declaration can accept a new name after default reductions.
            # The parse loop resolves the remaining ambiguity for function calls.
            if nxt == "(" or self._can_shift_identifier(self._parser_states, TOK_NEW_IDENT):
                return TOK_NEW_IDENT, Symbol(name=name, kind=TOK_NEW_IDENT, defined_file=filename, defined_line=line)
            accepts_func = self._token_has_explicit_action(state, TOK_USER_FUNC)
            accepts_var = self._token_has_explicit_action(state, TOK_GLOBAL_VAR)
            type_follows = nxt.isascii() and (nxt.isalpha() or nxt in ("[", ">"))
            if type_follows and self._token_has_explicit_action(state, TOK_TYPEDEF_SYM):
                self._record_inferred_extern(name, "type", filename, line, col)
                return TOK_TYPEDEF_SYM, Symbol(name=name, kind=TOK_TYPEDEF_SYM, gtype=self.ts.any_type, is_external=True)
            if accepts_func and not accepts_var:
                self._record_inferred_extern(name, "function", filename, line, col)
                return TOK_USER_FUNC, Symbol(name=name, kind=TOK_USER_FUNC, gtype=self.ts.any_func, is_external=True)
            if accepts_var or self.locals is not None:
                self._record_inferred_extern(name, "variable", filename, line, col)
                return TOK_GLOBAL_VAR, Symbol(name=name, kind=TOK_GLOBAL_VAR, gtype=self.ts.any_type,
                                              unresolved_constant=True, is_external=True)

        # 5. Brand-new identifier
        return TOK_NEW_IDENT, Symbol(name=name, kind=TOK_NEW_IDENT, defined_file=filename, defined_line=line)

    def _declare_global(self, sym: Symbol, *, private_file: Optional[str] = None) -> None:
        sym.is_static = private_file is not None
        if private_file is None:
            self.globals[sym.name] = sym
        else:
            # A static function definition can bind an earlier public prototype.
            if self.globals.get(sym.name) is sym:
                del self.globals[sym.name]
            self._static_symbols[private_file, sym.name] = sym

    def _declare_global_variable(self, sym: Symbol, var_type: GType, *, is_static: bool = False) -> None:
        sym.kind = TOK_GLOBAL_VAR
        sym.gtype = var_type
        self._declare_global(sym, private_file=sym.defined_file if is_static else None)
        if var_type.is_const_compile_time_primitive():
            return
        new_size = self.global_mem_bytes + var_type.size
        if var_type.array_len is not None and var_type.array_len < 0:
            new_size &= 0xFFFFFFFF  # Native allocation continues in uint32 after the dimension error.
        if new_size >= self.GLOBAL_MEMORY_LIMIT:
            self._report_code("e_noGlobalMemory")
        else:
            self.global_mem_bytes = new_size

    # ------------------------------------------------------------------
    # Include path resolution and deduplication
    # ------------------------------------------------------------------
    @staticmethod
    def _find_case_insensitive_path(base_dir: str, rel_path: str) -> Optional[str]:
        direct = os.path.join(base_dir, rel_path)
        if os.path.isfile(direct):
            return direct
        if not os.path.isdir(base_dir):
            return None
        cur = base_dir
        parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
        for part in parts:
            nxt = os.path.join(cur, part)
            if os.path.exists(nxt):
                cur = nxt
                continue
            try:
                entries = os.listdir(cur)
            except OSError:
                return None
            part_l = part.lower()
            matched = next((e for e in entries if e.lower() == part_l), None)
            if matched is None:
                return None
            cur = os.path.join(cur, matched)
        return cur if os.path.isfile(cur) else None

    def _resolve_include(self, inc_path: str) -> bool:
        norm = inc_path.replace("\\", "/")
        if not norm.lower().endswith(".galaxy"):
            norm_with_ext = norm + ".galaxy"
        else:
            norm_with_ext = norm
        key = norm_with_ext.lower()
        if key in self._included_files:
            return True

        attempted: list[str] = []
        filename, line, column = self.lexer.current_loc()
        origin = {"from_file": filename, "line": line, "column": column}
        if filename in self._official_sources and (norm.startswith("/") or ":" in norm or ".." in norm.split("/")):
            self._missing_includes.append(norm_with_ext)
            self._missing_include_details.append({"include": norm_with_ext, "attempted_paths": [], **origin})
            self._report_code("e_cantFindInclude", detail=f"invalid package-relative include: {inc_path}",
                              severity="error" if self.strict_includes else "warning", category="dependency")
            return True

        # 1. Custom resolver (e.g. MPQ / .SC2Map / directory map)
        if self.include_resolver is not None:
            res = self.include_resolver(norm_with_ext)
            if hasattr(self.include_resolver, "last_attempted"):
                for ap in getattr(self.include_resolver, "last_attempted"):
                    if ap not in attempted:
                        attempted.append(ap)
            if res is None and norm != norm_with_ext:
                res = self.include_resolver(norm)
                if hasattr(self.include_resolver, "last_attempted"):
                    for ap in getattr(self.include_resolver, "last_attempted"):
                        if ap not in attempted:
                            attempted.append(ap)
            if res is not None:
                fname, content = res
                self._included_files.add(key)
                self._loaded_includes.append({"include": inc_path, "resolved_path": fname, **origin})
                self.lexer.push_source(fname, content)
                return True

        # 2. Search include_dirs + directory of current file (also checking Base.SC2Data/ subdir)
        search_dirs: list[str] = []
        if self.lexer.current is not None:
            cur_file = self.lexer.current.filename
            # Avoid extracting a pseudo-directory from "<inline.galaxy>" or "map.SC2Map!MapScript.galaxy"
            archive_member = "!" in cur_file and not os.path.isfile(cur_file)
            if cur_file not in self._official_sources and not archive_member and not (cur_file.startswith("<") and cur_file.endswith(">")):
                cur_dir = os.path.dirname(cur_file)
                if cur_dir and os.path.isdir(cur_dir):
                    search_dirs.append(cur_dir)
        for d in self.include_dirs:
            if d and d not in search_dirs:
                search_dirs.append(d)

        for d in search_dirs:
            for root_prefix in ("", "Base.SC2Data"):
                base = os.path.join(d, root_prefix) if root_prefix else d
                for cand in (norm_with_ext, norm):
                    display_cand = os.path.join(base, cand)
                    if display_cand not in attempted:
                        attempted.append(display_cand)
                    found = self._find_case_insensitive_path(base, cand)
                    if found is not None:
                        with open(found, "r", encoding="utf-8", errors="replace") as f:
                            content = f.read()
                        self._included_files.add(key)
                        self._loaded_includes.append({"include": inc_path, "resolved_path": os.path.abspath(found), **origin})
                        self.lexer.push_source(os.path.abspath(found), content)
                        return True

        if self.official is not None:
            selected = self.official.find(norm_with_ext)
            if selected:
                package, path = selected
                content = path.read_text(encoding="utf-8-sig", errors="replace")
                self._included_files.add(key)
                self._official_sources.add(str(path))
                owner = "published_package" if package.startswith("bnet:") else "official_package"
                if package in self.official.report["local_packages"]:
                    owner = "local_package"
                self._loaded_includes.append({"include": inc_path, "resolved_path": str(path), owner: package, **origin})
                self.lexer.push_source(str(path), content)
                return True

        # Record missing include; distinguish TriggerLibs/natives builtin-signatures-only stub!
        self._missing_includes.append(norm_with_ext)
        self._missing_include_details.append({"include": norm_with_ext, "attempted_paths": attempted, **origin})
        tried_hint = f"; tried: {', '.join(attempted[:4])}" if attempted else "; no search directories configured"
        if len(attempted) > 4:
            tried_hint += f" (+{len(attempted) - 4} more)"

        if key == "triggerlibs/natives.galaxy" and self.engine_natives:
            self._stubbed_includes.append({
                "include": norm_with_ext,
                "reason": "builtin_native_signatures_only",
                "note": (
                    "2,874 engine native function signatures are preloaded, but constants/typedefs/structs "
                    "from TriggerLibs/natives.galaxy (e.g. c_maxPlayers) are NOT loaded."
                ),
            })
            detail = (
                f"{inc_path} (file not found; built-in native function signatures are loaded, "
                f"but natives.galaxy constants/typedefs such as c_maxPlayers are missing; "
                f"pass -I pointing to the directory containing TriggerLibs{tried_hint})"
            )
            self._report_code("e_cantFindInclude", detail=detail,
                              severity="error" if self.strict_includes else "warning", category="dependency")
            return True

        parent_hint = (
            "pass -I pointing to the parent directory containing TriggerLibs"
            if key.startswith("triggerlibs/")
            else "pass -I/--include-dir to resolve"
        )
        self._report_code("e_cantFindInclude", detail=f"{inc_path} ({parent_hint}{tried_hint})",
                          severity="error" if self.strict_includes else "warning", category="dependency")
        return True

    # ------------------------------------------------------------------
    # Main Entrypoint: LALR(1) Parse Loop
    # ------------------------------------------------------------------
    def compile(self, filename: str, source: str) -> CheckResult:
        self._parse(filename, source)
        return self._result(filename)

    def _parse(self, filename: str, source: str) -> None:
        self.lexer.push_source(filename, source)

        yytranslate = self.bison["yytranslate"]
        yyr1 = self.bison["yyr1"]
        yyr2 = self.bison["yyr2"]
        yydefact = self.bison["yydefact"]
        yydefgoto = self.bison["yydefgoto"]
        yypact = self.bison["yypact"]
        yypgoto = self.bison["yypgoto"]
        yytable = self.bison["yytable"]
        yycheck = self.bison["yycheck"]
        YYNTOKENS = self.bison["YYNTOKENS"]
        YYPACT_NINF = self.bison["YYPACT_NINF"]
        YYTABLE_NINF = self.bison["YYTABLE_NINF"]
        YYLAST = self.bison["YYLAST"]
        YYFINAL = self.bison["YYFINAL"]

        state_stack = self._parser_states
        state_stack.clear()
        val_stack: list[object] = [None]
        state = 0
        errstatus = 0
        yychar = -2  # YYEMPTY
        yylval: object = None
        last_tok_text = ""
        undeclared_call = False

        while True:
            state_stack.append(state)
            if len(state_stack) > 10000:
                self._report_code("e_stateStackOverflow")
                break

            yyn = yypact[state]
            if yyn == YYPACT_NINF:
                yyn = yydefact[state]
                if yyn == 0:
                    goto_error = True
                else:
                    goto_error = False
                    reduce_rule = yyn
            else:
                if yychar == -2:
                    tok = self.lexer.next_token()
                    yychar = tok.kind
                    yylval = tok.value
                    last_tok_text = tok.text
                    undeclared_call = (yychar == TOK_NEW_IDENT and self.lexer.peek_next_non_ws() == "("
                                       and not self._can_shift_identifier(state_stack, TOK_NEW_IDENT)
                                       and self._can_shift_identifier(state_stack, TOK_USER_FUNC))
                    if (undeclared_call and tok.text not in self._unregistered_natives
                            and (self.standalone_script or self._incomplete_mod_graph or self._missing_includes or self.allow_unknown_externs)):
                        location = (tok.file, tok.line, tok.col)
                        self._undeclared_calls.setdefault(tok.text, location)
                        self._record_inferred_extern(tok.text, "function", *location)
                        yychar = TOK_USER_FUNC
                        yylval = Symbol(name=tok.text, kind=TOK_USER_FUNC, gtype=self.ts.any_func, is_external=True)

                if yychar <= 0:
                    yytoken = 0
                    yychar = 0
                else:
                    yytoken = yytranslate[yychar] if yychar <= 0x160 else 2

                idx = yyn + yytoken
                if 0 <= idx <= YYLAST and yycheck[idx] == yytoken:
                    action = yytable[idx]
                    if action > 0:
                        if action == YYFINAL:
                            break
                        if errstatus > 0:
                            errstatus -= 1
                        state = action
                        if yychar != 0:
                            yychar = -2
                        val_stack.append(yylval)
                        continue
                    elif action == 0 or action == YYTABLE_NINF:
                        goto_error = True
                    else:
                        goto_error = False
                        reduce_rule = -action
                else:
                    yyn = yydefact[state]
                    if yyn == 0:
                        goto_error = True
                    else:
                        goto_error = False
                        reduce_rule = yyn

            if not goto_error:
                # Execute reduction for rule `reduce_rule`
                n_rhs = yyr2[reduce_rule]
                case_id = reduce_rule - 2
                # Run exact semantic action
                sem_val, force_err = self._reduce(case_id, n_rhs, val_stack)
                if force_err:
                    # Pop error-recovery state frame
                    if n_rhs > 0:
                        del state_stack[-n_rhs:]
                        del val_stack[-n_rhs:]
                    state = state_stack[-1]
                    goto_error = True
                else:
                    if n_rhs > 0:
                        del state_stack[-n_rhs:]
                        del val_stack[-n_rhs:]
                    val_stack.append(sem_val)
                    lhs_nt = yyr1[reduce_rule] - YYNTOKENS
                    top_state = state_stack[-1]
                    g_idx = yypgoto[lhs_nt] + top_state
                    if 0 <= g_idx <= YYLAST and yycheck[g_idx] == top_state:
                        state = yytable[g_idx]
                    else:
                        state = yydefgoto[lhs_nt]
                    continue

            # Syntax error reporting and LALR(1) panic-mode recovery
            if errstatus == 0:
                if undeclared_call and yychar == TOK_NEW_IDENT:
                    code = self.id_to_err.get(self.expected_err_id, "e_syntaxError")
                    description = ("unregistered_native_call" if last_tok_text in self._unregistered_natives
                                   else "unresolved_function_declaration")
                    self._add_diag(code, *self.lexer.current_loc(), detail=last_tok_text, description=description)
                else:
                    near = f"near {last_tok_text!r}" if last_tok_text else "at end of file"
                    self._report_id(self.expected_err_id, detail=near)
            elif errstatus == 3:
                if yychar <= 0:
                    break
                yychar = -2

            errstatus = 3
            # Pop states until one can shift `error` token (yytoken == 1)
            recovered = False
            while True:
                p = yypact[state]
                if p != YYPACT_NINF:
                    eidx = p + 1
                    if 0 <= eidx <= YYLAST and yycheck[eidx] == 1:
                        nxt = yytable[eidx]
                        if nxt > 0:
                            state = nxt
                            recovered = True
                            break
                if len(state_stack) <= 1:
                    break
                state_stack.pop()
                val_stack.pop()
                state = state_stack[-1]

            if not recovered or state == YYFINAL:
                break
            val_stack.append(yylval)

    def _result(self, filename: str) -> CheckResult:
        unavailable_mods = self.official.unavailable_mods if self.official else set()
        for package in self._unknown_parents:
            self._add_diag("unknown_mod_parents", self.official.report["document_info"], 0, 0,
                           detail=package, severity="warning", category="dependency")
        for ref, reason in self._missing_mods.items():
            severity = "error" if self.strict_includes and ref not in unavailable_mods else "warning"
            self._add_diag("unresolved_mod_dependency", self.official.report["document_info"], 0, 0,
                           detail=f"{ref}: {reason}", severity=severity, category="dependency")
        includes_complete = not (self._missing_includes or self._stubbed_includes)
        missing_mods_only = includes_complete and self._incomplete_mod_graph and self._missing_mods.keys() == unavailable_mods
        deps_complete = includes_complete and not self._incomplete_mod_graph
        # An unavailable DocumentInfo mod can contain assets alone. With every
        # include loaded, uncertainty about external definitions is advisory.
        strict_externs = self.allow_unknown_externs is False and not missing_mods_only
        check_undef_as_error = (deps_complete and not self.standalone_script) or strict_externs
        missing_body = False
        for sym, (rf, rl, rc) in self._referenced_user_funcs.items():
            if not sym.has_body:
                missing_body = True
                local_error = sym.is_static or (deps_complete and not self.standalone_script)
                self._add_diag("e_undefFunction", rf, rl, rc,
                               detail=f"{sym.name} (declared at {sym.defined_file}:{sym.defined_line})",
                               severity="error" if sym.is_static or check_undef_as_error else "warning",
                               category="source" if local_error else "context",
                               description="missing_static_function_body" if sym.is_static else None)

        inferred_list = list(self._inferred_externs.values())
        private_functions = {name for (_, name), sym in self._static_symbols.items() if sym.kind == TOK_USER_FUNC}
        call_is_warning = missing_mods_only or self._use_lenient_externs() or (self.standalone_script and not strict_externs)
        for name, location in self._undeclared_calls.items():
            hidden = name in private_functions
            self._add_diag("unresolved_function_declaration", *location,
                           detail=f"{name} (file-private declaration)" if hidden else name,
                           severity="warning" if call_is_warning and not hidden else "error",
                           category="source" if hidden else "context")
        other_externs = [ext for ext in inferred_list if ext["name"] not in self._undeclared_calls]
        if other_externs and (missing_mods_only or not self._use_lenient_externs()):
            first = other_externs[0]
            self._add_diag("unresolved_external", first["file"], first["line"], first["column"],
                           detail=f"{len(other_externs)} unresolved name(s), first: {first['name']}",
                           severity="warning" if missing_mods_only else "error", category="context")
        ok = len(self.errors) == 0
        verified = ok and deps_complete and not inferred_list and not missing_body
        status = "failed" if not ok else ("frontend_ok" if verified else "incomplete")

        global_symbols = (*self.globals.values(), *self._static_symbols.values())
        return CheckResult(
            ok=ok,
            verified=verified,
            status=status,
            file=filename,
            source={"kind": "inline", "path": filename},
            errors=self.errors,
            warnings=self.warnings,
            dependencies={
                "complete": deps_complete,
                "include_dirs": self.include_dirs,
                **({"official_libraries": self.official.report} if self.official is not None else {}),
                "builtin_natives_loaded": len(self.engine_natives),
                "loaded_includes": self._loaded_includes,
                "missing_includes": self._missing_include_details,
                "stubbed_includes": self._stubbed_includes,
                "inferred_externs": inferred_list,
            },
            coverage={
                "lexer": True,
                "parser_lalr1": True,
                "type_and_semantics": True,
                "referenced_functions_defined": check_undef_as_error or (deps_complete and not missing_body),
                "global_local_memory_limits": True,
                "jump_offset_bounds": False,
                "bytecode_size_limit_8mb": False,
            },
            stats={
                "tokens": self.lexer.token_count,
                "globals": sum(s.kind == TOK_GLOBAL_VAR for s in global_symbols),
                "functions": sum(s.kind == TOK_USER_FUNC for s in global_symbols),
                "structs": len([s for s in self.globals.values() if s.kind == TOK_TYPEDEF_SYM and s.gtype and s.gtype.kind == "struct"]),
                "typedefs": len([s for s in self.globals.values() if s.kind == TOK_TYPEDEF_SYM and s.gtype and s.gtype.kind != "struct"]),
                "global_memory_bytes": self.global_mem_bytes,
                "loaded_includes_count": len(self._loaded_includes),
                "missing_includes": self._missing_includes,
                "stubbed_includes": [s["include"] for s in self._stubbed_includes],
                "external_symbols_count": len(self._external_symbols),
            },
        )

    # ------------------------------------------------------------------
    # Grammar Reduction Semantic Actions
    # ------------------------------------------------------------------
    def _reduce(self, c: int, n: int, vs: list[object]) -> tuple[object, bool]:
        """
        Executes semantic action for Bison rule (case_id = rule - 2).
        In C: `*v6` == `vs[-1]`, `*(v6 - k)` == `vs[-(k+1)]`, default `v31` == `vs[-n]` (or None if n==0).
        Returns (semantic_value, force_bison_error_recovery).
        """
        v31: object = vs[-n] if n > 0 else None

        # Helper to safely extract GType / ExprNode
        def as_type(obj: object) -> GType:
            return obj if isinstance(obj, GType) else self.ts.prim("4")

        def as_expr(obj: object) -> ExprNode:
            if isinstance(obj, ExprNode):
                return obj
            return ExprNode(self.ts.prim("4"))

        # Reset expected error helper (LABEL_178 in C sets *(compiler+40) = e_syntaxError)
        def reset_err() -> None:
            self.expected_err_id = 537329670

        # ---- Top-level & include ----
        if c == 0:
            self.loop_depth = 0
            return v31, False
        if c == 1:
            self.expected_err_id = 537329689  # e_expectedInclude
            return v31, False
        if c == 2:
            inc_path = vs[-1]
            if isinstance(inc_path, str):
                self._resolve_include(inc_path)
            reset_err()
            return v31, False
        if c == 9:
            self._report_code("e_unexpectedBreak")
            return v31, False
        if c == 10:
            self._report_code("e_unexpectedContinue")
            return v31, False

        # ---- typedef (case 11) ----
        if c == 11:
            # typedef <type> <ident> [old_dim] ;
            src_type = as_type(vs[-4])
            sym = vs[-3]
            if isinstance(sym, Symbol):
                sym.kind = TOK_TYPEDEF_SYM
                sym.gtype = src_type
                self.globals[sym.name] = sym
            reset_err()
            return v31, False

        # Pass-through rules (cases 12,13,14,59..63,122,140,146,147,163..166,187,210,211,215,251)
        if c in (12, 13, 14, 59, 60, 61, 62, 63, 122, 140, 146, 147, 163, 164, 165, 166, 187, 210, 211, 215, 251):
            return vs[-1], False

        # ---- Array type: type '[' expr ']' (case 15) ----
        if c == 15:
            elem_type = as_type(vs[-4])
            dim_expr = as_expr(vs[-2])
            pending = dim_expr.unresolved_constant and dim_expr.allows_array_dimension
            if not pending and (not dim_expr.is_const_expr or not dim_expr.allows_array_dimension or dim_expr.const_val is None):
                self._report_code("e_expectedConstExpr")
            if dim_expr.const_val is not None and dim_expr.const_val <= 0:
                self._report_code("e_illegalArraySize", detail=f"size={dim_expr.const_val}")
            dim = dim_expr.const_val
            if dim is None and not pending:
                dim = 1  # Continue parsing after a diagnosed invalid dimension.
            reset_err()
            return self.ts.make_array(elem_type, dim), False

        # ---- const <type> (case 16) ----
        if c == 16:
            reset_err()
            return self.ts.make_const(as_type(vs[-1])), False

        # ---- Primitive & handle type keywords (cases 17..55, 64) ----
        _PRIM_MAP = {
            17: "?", 18: "1", 19: "'", 20: "2", 21: "{", 22: "3", 23: "4", 24: "s",
            26: "a", 27: "i", 28: "e", 29: "j", 30: "b", 31: "z", 32: "c", 33: "M",
            34: "k", 35: "q", 36: "h", 37: "m", 38: "o", 39: "l", 40: "p", 41: "r",
            42: "R", 43: "n", 44: "d", 45: "x", 46: "t", 47: "y", 48: "T", 49: "U",
            50: "f", 51: "u", 52: "v", 53: "W", 54: "w", 55: "g", 64: "-",
        }
        if c in _PRIM_MAP:
            return self.ts.prim(_PRIM_MAP[c]), False

        # Typedef symbol -> its GType (case 25)
        if c == 25:
            sym = vs[-1]
            if isinstance(sym, Symbol) and sym.gtype is not None:
                return sym.gtype, False
            return self.ts.prim("4"), False

        # ---- funcref<F>, arrayref<T>, structref<S> (cases 56, 57, 58) ----
        if c == 56:
            self.expected_err_id = 537329696  # e_expectedRefFunc
            sym = vs[-2]
            if isinstance(sym, Symbol) and sym.gtype is not None and sym.gtype.is_func_like():
                # Nested funcref inside funcref parameters is disallowed -> e_noNestedFunc
                if "%" in sym.gtype.mangled:
                    self._report_code("e_noNestedFunc")
                return self.ts.make_funcref(sym.gtype), False
            self._report_code("e_expectedRefFunc")
            return self.ts.prim("4"), False
        if c == 57:
            self.expected_err_id = 537329695  # e_expectedRefArray
            sym = vs[-2]
            if isinstance(sym, Symbol) and sym.gtype is self.ts.any_type:
                return self.ts.make_arrayref(self.ts.make_array(self.ts.any_type, None)), False
            if isinstance(sym, Symbol) and sym.gtype is not None and sym.gtype.tag_char() == "[":
                return self.ts.make_arrayref(sym.gtype), False
            self._report_code("e_expectedRefArray")
            return self.ts.prim("4"), False
        if c == 58:
            self.expected_err_id = 537329697  # e_expectedRefStruct
            sym = vs[-2]
            if isinstance(sym, Symbol) and sym.gtype is self.ts.any_type:
                return self.ts.make_structref(self.ts.any_type), False
            if isinstance(sym, Symbol) and sym.gtype is not None and sym.gtype.tag_char() == "<":
                return self.ts.make_structref(sym.gtype), False
            self._report_code("e_expectedRefStruct")
            return self.ts.prim("4"), False

        # ---- Contextual expected-error markers (cases 65..71, 73, 76, 79, 84..87, 92, 94, 103, 109, 129, 130, 134..138, 154, 182, 196, 200..208, 212, 213) ----
        if c == 65:
            self.expected_err_id = 537329704; return v31, False  # e_expectedTypedefType
        if c == 66:
            self.expected_err_id = 537329703; return vs[-1], False  # e_expectedTypedefIdent
        if c == 67:
            self.expected_err_id = 537329763; return vs[-1], False  # e_expectedTypedefSemicolon
        if c == 68:
            self.expected_err_id = 537329684; return v31, False  # e_expectedConstExpr
        if c == 69:
            self.expected_err_id = 537329694; return v31, False  # e_expectedParams
        if c in (70, 71):
            self.expected_err_id = 537329702; return v31, False  # e_expectedType

        # ---- struct definition (cases 72, 74, 75, 80, 83) ----
        if c == 72:
            sym = vs[-1]
            sname = sym.name if isinstance(sym, Symbol) else "<anon>"
            st = self.ts.make_struct(sname)
            if isinstance(sym, Symbol):
                sym.kind = TOK_TYPEDEF_SYM
                sym.gtype = st
                self.globals[sym.name] = sym
            self.declaring_struct = st
            self.active_struct = st
            return st, False
        if c in (73, 76, 79):
            self.expected_err_id = 537329764; return v31, False  # e_expectedStructSemicolon
        if c == 74:
            if self.declaring_struct is not None:
                self.declaring_struct.struct_complete = True
            self.declaring_struct = None
            self.active_struct = None
            reset_err()
            return v31, False
        if c == 75:
            # struct Foo; -> e_noForwardSupport
            self._report_code("e_noForwardSupport")
            reset_err()
            return v31, False
        if c == 80:
            # Struct field: <type> <field_name> [old_dim] ;
            ft = as_type(vs[-5])
            fsym = vs[-4]
            if ft.is_void_or_array_of_void():
                self._report_code("e_noVoidVars")
            if ft.contains_data_ref():
                self._report_code("e_noDataRefGlobals")
            if self.declaring_struct is not None and isinstance(fsym, Symbol):
                # Check self-nesting / incomplete struct definitions
                if self._contains_incomplete_struct(ft, self.declaring_struct):
                    self._report_code("e_noNestedStruct", detail=fsym.name)
                elif fsym.name in self.declaring_struct.fields:
                    self._report_code("e_redefinedField", detail=fsym.name)
                else:
                    off = self.declaring_struct.size
                    self.declaring_struct.fields[fsym.name] = (ft, off)
                    self.declaring_struct.field_order.append(fsym.name)
                    self.declaring_struct.size += ft.size
            self.expected_err_id = 537329756  # e_errorParsingStruct
            return v31, False
        if c == 83:
            self._report_code("e_redefinedField")
            return None, True
        if c == 84:
            self.expected_err_id = 537329701; return v31, False  # e_expectedStructIdent
        if c == 85:
            self.expected_err_id = 537329769; return vs[-1], False  # e_expectedStructOpenBrace
        if c == 86:
            self.expected_err_id = 537329687; return v31, False  # e_expectedFieldType
        if c == 87:
            self.expected_err_id = 537329686; return vs[-1], False  # e_expectedFieldName

        # ---- Global variable declarations (cases 88, 89, 90, 95) ----
        if c in (88, 89):
            is_static = (c == 88)
            vt = as_type(vs[-5])
            sym = vs[-4]
            init = vs[-2]
            if vt.is_void_or_array_of_void():
                self._report_code("e_noVoidVars")
            if vt.contains_data_ref():
                self._report_code("e_noDataRefGlobals")
            if isinstance(sym, Symbol):
                self._declare_global_variable(sym, vt, is_static=is_static)
            if init is not None:
                init_e = as_expr(init)
                self._validate_assign(vt, init_e, is_init=True, lhs_is_lvalue=True)
                if isinstance(sym, Symbol) and vt.is_const_compile_time_primitive() and init_e.is_const_expr:
                    sym.const_val = init_e.constant_as(vt)
                    sym.unresolved_constant = init_e.unresolved_constant
            elif vt.is_const():
                self._report_code("e_constInitRequired")
            reset_err()
            return None, False
        if c == 90:
            # const <handle_type> <name> = null ;
            vt = self.ts.make_const(as_type(vs[-5]))
            sym = vs[-4]
            if isinstance(sym, Symbol):
                self._declare_global_variable(sym, vt)
            self._validate_assign(vt, ExprNode(self.ts.prim(".")), is_init=True, lhs_is_lvalue=True)
            reset_err()
            return None, False
        if c in (91, 156, 160, 183, 186, 209):
            return None, False
        if c == 92:
            self.expected_err_id = 537329762; return v31, False  # e_errorInitializingVar
        if c == 93:
            reset_err(); return vs[-1], False
        if c in (94, 109):
            self.expected_err_id = 537329760; return vs[-1], False  # e_errorFuncOrVar
        if c == 95:
            self._report_code("e_expectedUnusedGlobalName")
            return None, True

        # ---- Functions & Prototypes (cases 101..111) ----
        if c == 101:
            # Prototype only: func_header ;
            self._pop_local_scope()
            reset_err()
            return None, False
        if c == 102:
            # Opening '{' of function body — check if function already defined!
            sym = vs[-1]
            if isinstance(sym, Symbol):
                if sym.has_body:
                    self._report_code("e_redefinedFuncName", detail=sym.name)
                sym.has_body = True
            self.current_func_sym = sym if isinstance(sym, Symbol) else None
            reset_err()
            return v31, False
        if c in (103, 154):
            self.expected_err_id = 537329757; return v31, False  # e_errorParsingFunction
        if c == 104:
            # Function definition complete: check local frame size and return paths
            fn_sym = vs[-6]
            body = vs[-3]
            if self.local_mem_bytes > self.LOCAL_MEMORY_LIMIT:
                self._report_code("e_localsTooLarge", detail=f"{self.local_mem_bytes} bytes > 32767")
            if isinstance(body, StmtNode) and body.has_unreachable:
                self._report_code("e_unreachableCode", severity="warning")
            ret_t = self.current_func_ret
            if ret_t is not None and not ret_t.is_void():
                if not (isinstance(body, StmtNode) and body.returns):
                    fname = fn_sym.name if isinstance(fn_sym, Symbol) else ""
                    self._report_code("e_expectedReturn", detail=f"in function '{fname}'")
            self._pop_local_scope()
            self.current_func_ret = None
            self.current_func_sym = None
            reset_err()
            return None, False
        if c in (105, 107):
            # Before '(' of function header: ret_type func_name
            ret_t = as_type(vs[-3])
            sym = vs[-2]
            if ret_t.contains_data_ref():
                self._report_code("e_noDataRefGlobals")
            if isinstance(sym, Symbol):
                if sym.kind == TOK_NEW_IDENT:
                    sym.kind = 258  # pending function
                    self._declare_global(sym, private_file=sym.defined_file if c == 105 else None)
                elif c == 105 and sym.kind == TOK_USER_FUNC and not sym.is_static and not sym.is_external:
                    self._declare_global(sym, private_file=self.lexer.current_loc()[0])
            if ret_t.is_const():
                self._report_code("e_constNotAllowedHere")
            self._push_local_scope(in_params=True)
            return v31, False
        if c in (106, 108):
            # Complete function header: [static] ret_type name ( params )
            ret_t = as_type(vs[-6])
            sym = vs[-5]
            params = vs[-2] if isinstance(vs[-2], list) else []
            fn_t = self.ts.make_func(ret_t, params, is_native=False)
            if isinstance(sym, Symbol):
                if sym.kind == 258:
                    sym.kind = TOK_USER_FUNC
                    sym.gtype = fn_t
                elif sym.gtype is not None and not sym.gtype.matches_known_shape(fn_t):
                    self._report_code(
                        "e_prototypeMismatch",
                        detail=f"{sym.name}: expected {sym.gtype.pretty()}, got {fn_t.pretty()}",
                    )
            self.in_params = False
            self.current_func_ret = ret_t
            self.expected_err_id = 537329688  # e_expectedFuncBody
            return sym, False
        if c == 110:
            self._report_code("e_expectedUnusedFuncName")
            return None, True
        if c == 111:
            self._report_code("e_redefinedFuncName")
            return None, True

        # ---- Parameters (cases 121..132) ----
        if c == 121:
            return [], False  # empty parameter list
        if c == 123:
            return [as_type(vs[-1])], False
        if c == 124:
            lst = list(vs[-3]) if isinstance(vs[-3], list) else []
            lst.append(as_type(vs[-1]))
            return lst, False
        if c == 125:
            # Unnamed param type (prototype)
            pt = as_type(vs[-1])
            if pt.is_void_or_array_of_void():
                self._report_code("e_noVoidVars")
            elif not pt.is_valid_param_type():
                self._report_code("e_badParameterType", detail=pt.pretty())
            return pt, False
        if c == 126:
            # Named param: type name [old_dim]
            pt = as_type(vs[-3])
            psym = vs[-2]
            if pt.is_void_or_array_of_void():
                self._report_code("e_noVoidVars")
            elif not pt.is_valid_param_type():
                self._report_code("e_badParameterType", detail=pt.pretty())
            if isinstance(psym, Symbol) and self.locals is not None:
                if psym.name in self.locals:
                    self._report_code("e_redefinedParam", detail=psym.name)
                else:
                    self.locals[psym.name] = Symbol(name=psym.name, kind=TOK_LOCAL_VAR, gtype=pt)
            return pt, False
        if c == 129:
            self.expected_err_id = 537329760; return vs[-1], False
        if c == 130:
            self.expected_err_id = 537329758; return v31, False  # e_errorParsingParameter
        if c == 132:
            self._push_local_scope(in_params=True)
            return v31, False

        # ---- native declaration (case 133..138) ----
        if c == 133:
            ret_t = as_type(vs[-7])
            sym = vs[-6]
            params = vs[-3] if isinstance(vs[-3], list) else []
            fn_t = self.ts.make_func(ret_t, params, is_native=True)
            if isinstance(sym, Symbol):
                if sym.kind == TOK_NATIVE_FUNC:
                    if sym.gtype is not None and not sym.gtype.matches_known_shape(fn_t):
                        self._report_code(
                            "e_nativeMismatch",
                            detail=f"{sym.name}: engine expects {sym.gtype.pretty()}, declared {fn_t.pretty()}",
                        )
                elif not self.engine_natives:
                    # With preloading disabled, explicit declarations supply the signatures.
                    # With the engine registry, action 133 only checks existing native symbols.
                    sym.kind = TOK_NATIVE_FUNC
                    sym.gtype = fn_t
                    self.globals[sym.name] = sym
            self._pop_local_scope()
            reset_err()
            return None, False
        if c == 134:
            self.expected_err_id = 537329759; return v31, False  # e_errorNativeReturnType
        if c == 135:
            self.expected_err_id = 537329692; return vs[-1], False  # e_expectedNativeName
        if c == 136:
            self.expected_err_id = 537329761; return vs[-1], False  # e_errorNativeFunc
        if c == 137:
            self.expected_err_id = 537329761
            if self.engine_natives:
                sym = vs[-1]
                sname = sym.name if isinstance(sym, Symbol) else str(sym)
                self._unregistered_natives.add(sname)
                self._report_code("e_expectedNativeName", detail=f"'{sname}' is not a registered SC2 native", severity="warning")
            return vs[-1], False
        if c == 138:
            self.expected_err_id = 537329765; return v31, False  # e_expectedNativeSemicolon

        # ---- Local declarations & statement lists (cases 139..162) ----
        if c in (139, 142, 157, 158):
            a = vs[-2] if n >= 2 else None
            b = vs[-1]
            return self._seq_stmt(a, b), False
        if c == 141:
            return vs[-1], False
        if c == 143:
            # Local variable declaration: type name [old_dim] [= init] ;
            vt = as_type(vs[-5])
            sym = vs[-4]
            init = vs[-2]
            if vt.is_void_or_array_of_void():
                self._report_code("e_noVoidVars")
            local_sym: Optional[Symbol] = None
            if isinstance(sym, Symbol) and self.locals is not None:
                local_sym = Symbol(name=sym.name, kind=TOK_LOCAL_VAR, gtype=vt)
                self.locals[sym.name] = local_sym
                if not vt.is_const_compile_time_primitive():
                    self.local_mem_bytes += vt.size
            if init is not None:
                init_e = as_expr(init)
                self._validate_assign(vt, init_e, is_init=True, lhs_is_lvalue=True)
                if local_sym is not None and vt.is_const_compile_time_primitive() and init_e.is_const_expr:
                    local_sym.const_val = init_e.constant_as(vt)
                    local_sym.unresolved_constant = init_e.unresolved_constant
            elif vt.is_const():
                self._report_code("e_constInitRequired")
            return StmtNode(), False
        if c == 145:
            # Old C-style array dimension after identifier -> e_oldStyleDimension!
            self._report_code("e_oldStyleDimension")
            return v31, False
        if c == 148:
            self._report_code("e_redefinedParam")
            return None, False
        if c == 153:
            reset_err(); return v31, False
        if c == 155:
            return vs[-3], False
        if c == 159:
            return self._seq_stmt(vs[-2], vs[-1]), False
        if c == 162:
            return StmtNode(), False
        if c in (161, 184, 214):
            return vs[-2], False

        # ---- Statements: break / continue / breakpoint (cases 167, 168, 169) ----
        if c == 167:
            if self.loop_depth == 0:
                self._report_code("e_unexpectedBreak")
            return StmtNode(returns=False, terminates=True), False
        if c == 168:
            if self.loop_depth == 0:
                self._report_code("e_unexpectedContinue")
            return StmtNode(returns=False, terminates=True), False
        if c == 169:
            return StmtNode(), False

        # ---- Assignments (cases 170..180) ----
        if c == 170:
            lhs = as_expr(vs[-3])
            rhs = as_expr(vs[-1])
            self._validate_assign(lhs.gtype, rhs, is_init=False, lhs_is_lvalue=lhs.is_lvalue)
            return StmtNode(), False
        if 171 <= c <= 180:
            lhs = as_expr(vs[-3])
            rhs = as_expr(vs[-1])
            # Compound assignment validates the underlying binary op + assignment!
            if c in (171, 172):  # >>= <<=
                res_t, err = self.ts.check_shift_op(lhs.gtype, rhs.gtype)
            elif c == 173:  # +=
                res_t, err = self.ts.check_arith_op("+", lhs.gtype, rhs.gtype)
            elif c == 174:  # -=
                res_t, err = self.ts.check_arith_op("-", lhs.gtype, rhs.gtype)
            elif c in (175, 176, 177):  # *= /= %=
                res_t, err = self.ts.check_arith_op("*", lhs.gtype, rhs.gtype)
            else:  # &= ^= |=
                res_t, err = self.ts.check_bitwise_op(lhs.gtype, rhs.gtype)
            if err:
                self._report_code(err, detail=f"{lhs.gtype.pretty()} op= {rhs.gtype.pretty()}")
            else:
                self._validate_assign(lhs.gtype, ExprNode(res_t or lhs.gtype), is_init=False, lhs_is_lvalue=lhs.is_lvalue)
            return StmtNode(), False

        # ---- return statement (cases 181, 182) ----
        if c == 181:
            ret_expr = vs[-1]
            expected_ret = self.current_func_ret or self.ts.prim("-")
            if ret_expr is not None:
                e = as_expr(ret_expr)
                if expected_ret.is_void():
                    self._report_code("e_unexpectedReturn")
                elif not e.gtype.could_have_scalar_size():
                    self._report_code("e_noBulkCopy", detail=e.gtype.pretty())
                else:
                    ok, err = self.ts.check_assign_convert(e.gtype, expected_ret, src_is_lvalue=e.is_lvalue)
                    if not ok and err:
                        self._report_code(err, detail=f"cannot return {e.gtype.pretty()} as {expected_ret.pretty()}")
            else:
                if not expected_ret.is_void():
                    self._report_code("e_expectedReturn")
            reset_err()
            return StmtNode(returns=True, terminates=True), False
        if c == 182:
            self.expected_err_id = 537329766; return v31, False  # e_expectedReturnSemicolon

        # ---- Function call (cases 185, 188, 189) ----
        if c == 185:
            callee_expr = as_expr(vs[-4])
            args: list[ExprNode] = vs[-2] if isinstance(vs[-2], list) else []
            fn_t = callee_expr.gtype
            if fn_t.kind == "any" or (fn_t.is_func_like() and fn_t.params is None):
                return ExprNode(self.ts.any_type, is_lvalue=False), False
            if not fn_t.is_func_like():
                self._report_code("e_notFunction", detail=fn_t.pretty())
                return ExprNode(self.ts.prim("4")), False
            expected_params = fn_t.params or []
            if len(args) != len(expected_params):
                cname = callee_expr.sym.name if callee_expr.sym else fn_t.pretty()
                self._report_code(
                    "e_paramCountMismatch",
                    detail=f"{cname}: expected {len(expected_params)} arg(s), got {len(args)}",
                )
            else:
                for idx, (arg, ptype) in enumerate(zip(args, expected_params)):
                    if arg.gtype.mangled != ptype.mangled:
                        ok, _ = self.ts.check_assign_convert(arg.gtype, ptype, src_is_lvalue=arg.is_lvalue)
                        if not ok:
                            cname = callee_expr.sym.name if callee_expr.sym else fn_t.pretty()
                            self._report_code(
                                "e_paramTypeMismatch",
                                detail=f"{cname} arg #{idx+1}: expected {ptype.pretty()}, got {arg.gtype.pretty()}",
                            )
                            break
            ret_t = fn_t.inner if fn_t.inner is not None else self.ts.prim("-")
            return ExprNode(ret_t, is_lvalue=False), False
        if c == 188:
            return [as_expr(vs[-1])], False
        if c == 189:
            lst = list(vs[-3]) if isinstance(vs[-3], list) else []
            lst.append(as_expr(vs[-1]))
            return lst, False

        # ---- Control flow: if / while / do-while / for (cases 190..199) ----
        if c == 190:
            # if (cond) { body }
            cond = as_expr(vs[-3])
            ok, err = self.ts.check_bool_cond(cond.gtype)
            if not ok and err:
                self._report_code(err, detail=cond.gtype.pretty())
            body = vs[-1] if isinstance(vs[-1], StmtNode) else StmtNode()
            reset_err()
            return StmtNode(returns=False, terminates=False, has_unreachable=body.has_unreachable), False
        if c in (191, 192):
            # if (cond) { then } else { else } / else if ...
            cond = as_expr(vs[-5])
            ok, err = self.ts.check_bool_cond(cond.gtype)
            if not ok and err:
                self._report_code(err, detail=cond.gtype.pretty())
            then_s = vs[-3] if isinstance(vs[-3], StmtNode) else StmtNode()
            else_s = vs[-1] if isinstance(vs[-1], StmtNode) else StmtNode()
            reset_err()
            return StmtNode(
                returns=then_s.returns and else_s.returns,
                terminates=then_s.terminates and else_s.terminates,
                has_unreachable=then_s.has_unreachable or else_s.has_unreachable,
            ), False
        if c in (193, 195, 198):
            self.loop_depth += 1
            return v31, False
        if c == 194:
            # while (cond) { body }
            cond = as_expr(vs[-4])
            ok, err = self.ts.check_bool_cond(cond.gtype)
            if not ok and err:
                self._report_code(err, detail=cond.gtype.pretty())
            body = vs[-1] if isinstance(vs[-1], StmtNode) else StmtNode()
            self.loop_depth = max(0, self.loop_depth - 1)
            reset_err()
            return StmtNode(returns=False, terminates=False, has_unreachable=body.has_unreachable), False
        if c == 196:
            self.expected_err_id = 537329768; return v31, False  # e_expectedDoWhileSemicolon
        if c == 197:
            # do { body } while (cond) ;
            cond = as_expr(vs[-4])
            ok, err = self.ts.check_bool_cond(cond.gtype, do_while=True)
            if not ok and err:
                self._report_code(err, detail=cond.gtype.pretty())
            body = vs[-7] if isinstance(vs[-7], StmtNode) else StmtNode()
            self.loop_depth = max(0, self.loop_depth - 1)
            reset_err()
            # The editor's do-while node can fall through even when its body returns.
            return StmtNode(has_unreachable=body.has_unreachable), False
        if c == 199:
            # for (init; cond; step) { body }
            cond = vs[-6]
            if cond is not None:
                ok, err = self.ts.check_bool_cond(as_expr(cond).gtype)
                if not ok and err:
                    self._report_code(err, detail=as_expr(cond).gtype.pretty())
            body = vs[-1] if isinstance(vs[-1], StmtNode) else StmtNode()
            self.loop_depth = max(0, self.loop_depth - 1)
            reset_err()
            return StmtNode(returns=False, terminates=False, has_unreachable=body.has_unreachable), False

        # Control flow contextual error markers
        if c in (200, 201, 206):
            self.expected_err_id = 537329691; return v31, False  # e_expectedLeftParen
        if c in (202, 205):
            self.expected_err_id = 537329693; return v31, False  # e_expectedOpenBrace
        if c == 203:
            self.expected_err_id = 537329681; return v31, False  # e_expectedBoolExpr
        if c in (204, 208):
            self.expected_err_id = 537329699; return vs[-1], False  # e_expectedRightParen
        if c in (207, 213):
            self.expected_err_id = 537329767; return vs[-1], False  # e_expectedForSemicolon
        if c == 212:
            self.expected_err_id = 537329767; return None, False

        # ---- Expressions (cases 216..252) ----
        if c == 216:
            # Array subscript: arr[idx]
            arr = as_expr(vs[-4])
            idx = as_expr(vs[-2])
            at = arr.gtype.strip_const()
            if at.kind == "any":
                if idx.gtype.kind != "any" and idx.gtype.strip_const().mangled != "4":
                    self._report_code("e_illegalIndex", detail=f"index has type {idx.gtype.pretty()}")
                return ExprNode(self.ts.any_type, is_lvalue=True), False
            if at.tag_char() not in ("[", "|"):
                self._report_code("e_notArray", detail=arr.gtype.pretty())
                return ExprNode(self.ts.prim("4"), is_lvalue=True), False
            if idx.gtype.kind != "any" and idx.gtype.strip_const().mangled != "4":
                self._report_code("e_illegalIndex", detail=f"index has type {idx.gtype.pretty()}")
            # Element type: for arrayref<T[N]>, unwrap '|' then '['
            inner = at.inner
            if at.tag_char() == "|" and inner is not None and inner.tag_char() == "[":
                elem_t = inner.inner or self.ts.prim("4")
            elif inner is not None:
                elem_t = inner
            else:
                elem_t = self.ts.prim("4")
            return ExprNode(elem_t, is_lvalue=True), False

        if c == 217:
            # Unary '+' (int, fixed, byte)
            e = as_expr(vs[-1])
            if e.gtype.kind != "any" and e.gtype.strip_const().mangled not in ("1", "3", "4"):
                self._report_code("e_typeMismatch", detail=f"unary + on {e.gtype.pretty()}")
            return ExprNode(e.gtype, is_const_expr=e.is_const_expr, const_val=e.const_val,
                            allows_array_dimension=e.allows_array_dimension, unresolved_constant=e.unresolved_constant), False

        if c == 218:
            # Unary '-' (int or fixed only)
            e = as_expr(vs[-1])
            if e.gtype.kind != "any" and e.gtype.strip_const().mangled not in ("3", "4"):
                self._report_code("e_typeMismatch", detail=f"unary - on {e.gtype.pretty()}")
            cv = _signed_int32(-e.const_val) if e.const_val is not None else None
            return ExprNode(e.gtype, is_const_expr=e.is_const_expr, const_val=cv,
                            unresolved_constant=e.unresolved_constant), False

        if c == 219:
            # The editor preserves the operand type (including const) and folds to 0 or 1.
            e = as_expr(vs[-1])
            bt = e.gtype.strip_const()
            if bt.kind != "any" and bt.mangled not in ("?", "1", "'", "3", "4") and not bt.is_handle_lowercase():
                self._report_code("e_noImplicitCast", detail=f"unary ! on {e.gtype.pretty()}")
            cv = (0 if e.const_val else 1) if e.const_val is not None else None
            return ExprNode(e.gtype, is_const_expr=e.is_const_expr, const_val=cv,
                            unresolved_constant=e.unresolved_constant), False

        if c == 220:
            # Unary '~' (byte, char, int)
            e = as_expr(vs[-1])
            if e.gtype.kind != "any" and e.gtype.strip_const().mangled not in ("1", "'", "4"):
                self._report_code("e_noImplicitCast", detail=f"unary ~ on {e.gtype.pretty()}")
            cv = (~e.const_val) if e.const_val is not None else None
            return ExprNode(e.gtype, is_const_expr=e.is_const_expr, const_val=cv,
                            unresolved_constant=e.unresolved_constant), False

        if c in (221, 222):
            # Global or local variable reference
            sym = vs[-1]
            if isinstance(sym, Symbol) and sym.gtype is not None:
                is_ce = sym.unresolved_constant or (sym.gtype.is_const_compile_time_primitive() and sym.const_val is not None)
                integral = sym.gtype.kind == "any" or sym.gtype.strip_const().mangled in ("1", "'", "4")
                return ExprNode(sym.gtype, is_lvalue=True, is_const_expr=is_ce, const_val=sym.const_val,
                                sym=sym, allows_array_dimension=integral, unresolved_constant=sym.unresolved_constant), False
            return ExprNode(self.ts.prim("4"), is_lvalue=True), False

        if c == 223:
            return ExprNode(self.ts.prim("4"), is_const_expr=True, const_val=int(vs[-1])), False
        if c == 224:
            return ExprNode(self.ts.prim("'"), is_const_expr=True, const_val=int(vs[-1])), False
        if c == 225:
            return ExprNode(self.ts.prim("3"), is_const_expr=True, const_val=int(vs[-1]),
                            allows_array_dimension=False), False
        if c == 226:
            return ExprNode(self.ts.prim("?"), is_const_expr=True, const_val=1, allows_array_dimension=False), False
        if c == 227:
            return ExprNode(self.ts.prim("?"), is_const_expr=True, const_val=0, allows_array_dimension=False), False
        if c == 228:
            return ExprNode(self.ts.prim("."), is_const_expr=True, const_val=0), False
        if c == 229:
            return ExprNode(self.ts.prim("s"), is_const_expr=True), False
        if c == 230:
            # Function name expression (callee or funcref value)
            sym = vs[-1]
            if isinstance(sym, Symbol) and sym.gtype is not None:
                if sym.kind == TOK_USER_FUNC and not sym.is_external and sym not in self._referenced_user_funcs:
                    self._referenced_user_funcs[sym] = self.lexer.current_loc()
                return ExprNode(sym.gtype, is_lvalue=False, sym=sym), False
            return ExprNode(self.ts.prim("4")), False

        # ---- Binary arithmetic / bitwise / shift / comparison / logical (cases 231..248) ----
        if 231 <= c <= 248:
            lhs = as_expr(vs[-3])
            rhs = as_expr(vs[-1])
            both_const = lhs.is_const_expr and rhs.is_const_expr and lhs.const_val is not None and rhs.const_val is not None
            pending = lhs.is_const_expr and rhs.is_const_expr and (lhs.unresolved_constant or rhs.unresolved_constant)
            cv: Optional[int] = None

            if c in (231, 232, 233, 234, 235):  # * / % + -
                op = {231: "*", 232: "/", 233: "%", 234: "+", 235: "-"}[c]
                res_t, err = self.ts.check_arith_op(op, lhs.gtype, rhs.gtype)
                if err:
                    self._report_code(err, detail=f"{lhs.gtype.pretty()} {op} {rhs.gtype.pretty()}")
                    res_t = lhs.gtype
                elif both_const and res_t and res_t.mangled in ("1", "3", "4"):
                    cv = _fold_arithmetic(op, lhs.constant_as(res_t), rhs.constant_as(res_t), res_t.mangled == "3")
                return ExprNode(res_t or lhs.gtype, is_const_expr=both_const or pending, const_val=cv,
                                unresolved_constant=pending), False

            if c in _CONSTANT_COMPARISONS:  # < > <= >= == !=
                check = self.ts.check_eq_op if c in (245, 246) else self.ts.check_rel_op
                _, err = check(lhs.gtype, rhs.gtype)
                if err:
                    op = {245: "==", 246: "!="}.get(c, "rel")
                    self._report_code(err, detail=f"{lhs.gtype.pretty()} {op} {rhs.gtype.pretty()}")
                elif both_const:
                    target = rhs.gtype if rhs.gtype.tag_char() == "3" else lhs.gtype
                    cv = int(_CONSTANT_COMPARISONS[c](lhs.constant_as(target), rhs.constant_as(target)))
                return ExprNode(self.ts.prim("?"), is_const_expr=both_const or pending, const_val=cv,
                                unresolved_constant=pending), False

            if c in (238, 239, 240):  # & ^ |
                res_t, err = self.ts.check_bitwise_op(lhs.gtype, rhs.gtype)
                if err:
                    self._report_code(err, detail=f"{lhs.gtype.pretty()} bitop {rhs.gtype.pretty()}")
                    res_t = lhs.gtype
                elif both_const and res_t and res_t.mangled in ("1", "4"):
                    a, b = lhs.const_val, rhs.const_val
                    cv = (a & b) if c == 238 else ((a ^ b) if c == 239 else (a | b))
                return ExprNode(res_t or lhs.gtype, is_const_expr=both_const or pending, const_val=cv,
                                unresolved_constant=pending), False

            if c in (241, 242):  # >> <<
                res_t, err = self.ts.check_shift_op(lhs.gtype, rhs.gtype)
                if err:
                    self._report_code(err, detail=f"{lhs.gtype.pretty()} shift {rhs.gtype.pretty()}")
                    res_t = lhs.gtype
                elif both_const and res_t and res_t.mangled in ("1", "4"):
                    a, b = lhs.const_val, rhs.const_val
                    sh = b & 31
                    cv = a >> sh if c == 241 else _signed_int32(a << sh)
                return ExprNode(res_t or lhs.gtype, is_const_expr=both_const or pending, const_val=cv,
                                unresolved_constant=pending), False

            if c in (247, 248):  # && ||
                res_t, err = self.ts.check_logical_op(lhs.gtype, rhs.gtype)
                if err:
                    self._report_code(err, detail=f"{lhs.gtype.pretty()} &&/|| {rhs.gtype.pretty()}")
                elif both_const:
                    cv = int(bool(lhs.const_val and rhs.const_val) if c == 247 else bool(lhs.const_val or rhs.const_val))
                return ExprNode(self.ts.prim("?"), is_const_expr=both_const or pending, const_val=cv,
                                unresolved_constant=pending), False

        # ---- Struct member access: expr '.' field (cases 249, 250, 252) ----
        if c == 249:
            lhs = as_expr(vs[-2])
            lt = lhs.gtype.strip_const()
            if lt.kind == "any":
                self.active_struct = self.ts.any_type
            elif lt.tag_char() == "<":
                self.active_struct = lt
            elif lt.tag_char() == "," and lt.inner is not None:
                self.active_struct = lt.inner.strip_const()
            else:
                self._report_code("e_requireStruct", detail=lhs.gtype.pretty())
                self.active_struct = None
            return v31, False
        if c == 250:
            self.active_struct = self.declaring_struct
            fsym = vs[-1]
            lhs = as_expr(vs[-4])
            if isinstance(fsym, Symbol) and fsym.gtype is not None:
                return ExprNode(fsym.gtype, is_lvalue=lhs.is_lvalue), False
            return lhs, False
        if c == 252:
            self._report_code("e_notStructField")
            self.active_struct = self.declaring_struct
            return None, True

        return v31, False

    # ------------------------------------------------------------------
    # Helper methods
    # ------------------------------------------------------------------
    def _push_local_scope(self, in_params: bool = False) -> None:
        self.locals = {}
        self.in_params = in_params
        self.local_mem_bytes = 0

    def _pop_local_scope(self) -> None:
        self.locals = None
        self.in_params = False
        self.local_mem_bytes = 0

    def _contains_incomplete_struct(self, t: GType, target: GType) -> bool:
        cur = t.strip_const()
        if cur is target:
            return True
        if cur.kind == "array" and cur.inner is not None:
            return self._contains_incomplete_struct(cur.inner, target)
        if cur.kind == "struct":
            for ft, _ in cur.fields.values():
                if self._contains_incomplete_struct(ft, target):
                    return True
        return False

    def _validate_assign(self, lhs_type: GType, rhs: ExprNode, is_init: bool, lhs_is_lvalue: bool) -> None:
        """Validate assignment and variable initialization semantics."""
        if lhs_type.is_const():
            if not is_init:
                self._report_code("e_constAssigned")
                return
            if lhs_type.is_const_compile_time_primitive() and not rhs.is_const_expr:
                self._report_code("e_constNotAllowedHere", detail="const primitive requires compile-time constant")
                return
        else:
            if not lhs_is_lvalue:
                self._report_code("e_badLValue")
                return
        ok, err = self.ts.check_assign_convert(rhs.gtype, lhs_type, src_is_lvalue=rhs.is_lvalue)
        if not ok and err:
            self._report_code(err, detail=f"cannot assign {rhs.gtype.pretty()} to {lhs_type.pretty()}")

    @staticmethod
    def _seq_stmt(a: object, b: object) -> StmtNode:
        sa = a if isinstance(a, StmtNode) else None
        sb = b if isinstance(b, StmtNode) else None
        if sa is None and sb is None:
            return StmtNode()
        if sa is None:
            return sb  # type: ignore
        if sb is None:
            return sa
        return StmtNode(
            returns=sa.returns or sb.returns,
            terminates=sa.terminates or sb.terminates,
            has_unreachable=sa.has_unreachable or sb.has_unreachable or sa.terminates,
        )
