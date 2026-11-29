from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional

# Canonical single-character type descriptors used by the Galaxy type system
CHAR_TO_NAME: dict[str, str] = {
    "-": "void",
    "?": "bool",
    "1": "byte",
    "'": "char",
    "2": "color",
    "{": "datetime",
    "3": "fixed",
    "4": "int",
    "s": "string",
    ".": "null",
    "a": "abilcmd",
    "i": "actor",
    "e": "actorscope",
    "j": "aifilter",
    "b": "bank",
    "z": "bitmask",
    "c": "camerainfo",
    "M": "doodad",
    "k": "effecthistory",
    "q": "generichandle",
    "h": "handle",
    "m": "marker",
    "o": "order",
    "l": "playergroup",
    "p": "point",
    "r": "region",
    "R": "revealer",
    "n": "sound",
    "d": "soundlink",
    "x": "text",
    "t": "timer",
    "y": "transmissionsource",
    "T": "trigger",
    "U": "unit",
    "f": "unitfilter",
    "u": "unitgroup",
    "v": "unitref",
    "W": "wave",
    "w": "waveinfo",
    "g": "wavetarget",
}

NAME_TO_CHAR: dict[str, str] = {v: k for k, v in CHAR_TO_NAME.items()}

# Type storage sizes (1 byte for bool/byte/char, 0 for void, 4 bytes for other primitives/handles)
PRIMITIVE_SIZES: dict[str, int] = {
    "-": 0,
    "?": 1,
    "1": 1,
    "'": 1,
}


@dataclass
class GType:
    """Represents a canonical Galaxy compiler type descriptor."""
    mangled: str
    kind: str  # 'prim', 'const', 'array', 'arrayref', 'struct', 'structref', 'func', 'native', 'funcref', 'params'
    size: int = 4
    inner: Optional["GType"] = None         # base type for const/array/arrayref/structref, ret type for func/funcref
    params: Optional[list["GType"]] = None  # parameter types for func/native/funcref/params
    array_len: Optional[int] = 0  # None when the bound needs an unresolved declaration
    struct_name: Optional[str] = None
    fields: dict[str, tuple["GType", int]] = field(default_factory=dict)  # field_name -> (type, offset)
    field_order: list[str] = field(default_factory=list)
    struct_complete: bool = True

    def is_const(self) -> bool:
        return self.kind == "const"

    def could_have_scalar_size(self) -> bool:
        """Scalar checks allow one or four bytes. Unresolved layouts give a lower bound."""
        if self.size in (1, 4):
            return True
        return self.size < 4 and self.has_unresolved_size()

    def has_unresolved_size(self) -> bool:
        if self.kind == "any" or self.array_len is None:
            return True
        if self.kind in ("array", "const") and self.inner is not None:
            return self.inner.has_unresolved_size()
        return self.kind == "struct" and any(t.has_unresolved_size() for t, _ in self.fields.values())

    def matches_known_shape(self, other: "GType") -> bool:
        """Compare declarations while an inferred type or array bound is unavailable."""
        if self.mangled == other.mangled or self.kind == "any" or other.kind == "any":
            return True
        if self.kind != other.kind or self.inner is None or other.inner is None:
            return False
        if self.kind == "array" and None not in (self.array_len, other.array_len) and self.array_len != other.array_len:
            return False
        if not self.inner.matches_known_shape(other.inner):
            return False
        if self.is_func_like() and (self.params is None or other.params is None):
            return True
        left, right = self.params or [], other.params or []
        return len(left) == len(right) and all(a.matches_known_shape(b) for a, b in zip(left, right))

    def strip_const(self) -> "GType":
        # Integral scalar types (byte, char, int)
        return self.inner if self.kind == "const" and self.inner is not None else self

    def tag_char(self) -> str:
        t = self.strip_const()
        return t.mangled[0] if t.mangled else "-"

    def is_void(self) -> bool:
        return self.strip_const().mangled == "-"

    def is_void_or_array_of_void(self) -> bool:
        # Numeric scalar types (byte, char, fixed, int)
        cur: Optional[GType] = self
        if cur.is_func_like():
            return False
        while cur is not None:
            if cur.mangled == "-":
                return True
            if cur.is_func_like():
                return False
            cur = cur.inner
        return False

    def is_func_like(self) -> bool:
        # Function-like types: '@' (user func), '$' (native func), '%' (funcref)
        return self.kind == "any_func" or self.tag_char() in ("@", "$", "%")

    def is_handle_lowercase(self) -> bool:
        # Lowercase primitive/handle descriptor: len == 1 and 'a' <= ch <= '{' (97..123)
        t = self.strip_const()
        return len(t.mangled) == 1 and 97 <= ord(t.mangled[0]) <= 123

    def is_nullable(self) -> bool:
        # Nullable types: uppercase handles, lowercase handles/objects, or function-like types
        t = self.strip_const()
        if t.mangled and 65 <= ord(t.mangled[0]) <= 90:
            return True
        if t.mangled and 97 <= ord(t.mangled[0]) <= 123:
            return True
        return t.is_func_like()

    def is_const_compile_time_primitive(self) -> bool:
        # Handle/object types eligible for reference/null checks:
        # Must start with '#' (const), inner must be in {bool '?', byte '1', char '\'', fixed '3', int '4'}
        # Note: 's' (string), '2' (color), '{' (datetime) return False!
        if not self.is_const():
            return False
        inner = self.strip_const()
        return inner.mangled in ("?", "1", "'", "3", "4")

    def contains_data_ref(self) -> bool:
        # Checks whether this type or any inner type is an arrayref ('|') or structref (',')
        cur: Optional[GType] = self
        while cur is not None:
            tc = cur.tag_char()
            if tc in ("|", ","):
                return True
            cur = cur.inner
        return False

    def is_valid_param_type(self) -> bool:
        # Valid function parameter/return scalar/ref type (no raw arrays or structs by value)
        tc = self.tag_char()
        if tc in ("[", "<"):
            return False
        return self.size in (0, 1, 4)

    def pretty(self) -> str:
        if self.kind == "prim":
            return CHAR_TO_NAME.get(self.mangled, self.mangled)
        if self.kind == "const" and self.inner:
            return f"const {self.inner.pretty()}"
        if self.kind == "array" and self.inner:
            return f"{self.inner.pretty()}[{self.array_len if self.array_len is not None else '?'}]"
        if self.kind == "arrayref" and self.inner:
            return f"arrayref<{self.inner.pretty()}>"
        if self.kind == "struct":
            return f"struct {self.struct_name}"
        if self.kind == "structref" and self.inner:
            return f"structref<{self.inner.struct_name or self.inner.pretty()}>"
        if self.kind in ("func", "native", "funcref"):
            ret_s = self.inner.pretty() if self.inner else "void"
            p_s = ", ".join(p.pretty() for p in (self.params or []))
            prefix = "funcref<" if self.kind == "funcref" else ""
            suffix = ">" if self.kind == "funcref" else ""
            return f"{prefix}{ret_s}({p_s}){suffix}"
        return self.mangled


class TypeSystem:
    """Manages canonical Galaxy types, implicit conversions, and operator typing rules."""

    def __init__(self) -> None:
        self._by_mangled: dict[str, GType] = {}
        for ch, name in CHAR_TO_NAME.items():
            sz = PRIMITIVE_SIZES.get(ch, 4)
            self._by_mangled[ch] = GType(mangled=ch, kind="prim", size=sz)
        # Wildcard 'any' type used ONLY in lenient-externs mode for symbols from missing includes
        self.any_type = GType(mangled="*", kind="any", size=0)
        self.any_func = GType(mangled="@*(*)", kind="any_func", size=4, inner=self.any_type, params=None)

    def prim(self, ch: str) -> GType:
        return self._by_mangled[ch]

    def by_name(self, name: str) -> GType:
        return self._by_mangled[NAME_TO_CHAR[name]]

    def make_const(self, base: GType) -> GType:
        if base.is_const():
            return base
        m = "#" + base.mangled
        if m not in self._by_mangled:
            self._by_mangled[m] = GType(mangled=m, kind="const", size=base.size, inner=base)
        return self._by_mangled[m]

    def make_array(self, elem: GType, length: Optional[int]) -> GType:
        m = f"[{length if length is not None else '?'}]{elem.mangled}"
        if m not in self._by_mangled:
            # Every legal bound is positive. Charge only the known minimum while unresolved.
            size = elem.size if length is None else elem.size * length
            if length is not None and length < 0:
                size &= 0xFFFFFFFF  # Recover the native storage size for an invalid dimension.
            self._by_mangled[m] = GType(
                mangled=m,
                kind="array",
                size=size,
                inner=elem,
                array_len=length,
            )
        return self._by_mangled[m]

    def make_arrayref(self, arr_type: GType) -> GType:
        m = "|" + arr_type.mangled
        if m not in self._by_mangled:
            self._by_mangled[m] = GType(mangled=m, kind="arrayref", size=4, inner=arr_type)
        return self._by_mangled[m]

    def make_struct(self, name: str) -> GType:
        m = f"<{name}>"
        t = GType(mangled=m, kind="struct", size=0, struct_name=name, struct_complete=False)
        self._by_mangled[m] = t
        return t

    def make_structref(self, st_type: GType) -> GType:
        m = "," + st_type.mangled
        if m not in self._by_mangled:
            self._by_mangled[m] = GType(mangled=m, kind="structref", size=4, inner=st_type)
        return self._by_mangled[m]

    def make_func(self, ret: GType, params: list[GType], is_native: bool = False) -> GType:
        prefix = "$" if is_native else "@"
        p_mangled = "".join(p.mangled for p in params) if params else "-"
        m = f"{prefix}{ret.mangled}({p_mangled})"
        if m not in self._by_mangled:
            self._by_mangled[m] = GType(
                mangled=m,
                kind="native" if is_native else "func",
                size=4,
                inner=ret,
                params=list(params),
            )
        return self._by_mangled[m]

    def make_funcref(self, fn_type: GType) -> GType:
        # Disallow nested funcref inside funcref parameters
        m = "%" + fn_type.mangled
        if m not in self._by_mangled:
            self._by_mangled[m] = GType(
                mangled=m,
                kind="funcref",
                size=4,
                inner=fn_type.inner,
                params=None if fn_type.params is None else list(fn_type.params),
            )
        return self._by_mangled[m]

    def same_signature(self, fn_a: GType, fn_b: GType) -> bool:
        if fn_a.inner is None or fn_b.inner is None:
            return False
        if not fn_a.inner.matches_known_shape(fn_b.inner):
            return False
        if fn_a.params is None or fn_b.params is None:
            return True
        pa = fn_a.params or []
        pb = fn_b.params or []
        if len(pa) != len(pb):
            return False
        return all(a.matches_known_shape(b) for a, b in zip(pa, pb))

    def can_basic_convert(self, src: GType, dst: GType) -> bool:
        """Validate explicit/implicit type conversion between source and destination types."""
        if src.kind == "any" or dst.kind == "any":
            return True
        if dst.mangled == "-":
            return False
        v8 = dst.strip_const()
        v9 = src.strip_const()
        if v9.mangled == v8.mangled:
            return True
        # byte ('1') -> int ('4') or fixed ('3')
        if v9.mangled == "1" and v8.mangled in ("4", "3"):
            return True
        # int ('4') -> byte ('1') or fixed ('3')
        if v9.mangled == "4" and v8.mangled in ("1", "3"):
            return True
        # null ('.') -> nullable type (uppercase obj, lowercase handle, func/funcref)
        if v9.mangled == "." and v8.is_nullable():
            return True
        # function ('@'/'$') -> funcref ('%') with matching return + params
        if v8.tag_char() == "%" and v9.is_func_like():
            if self.same_signature(v9, v8):
                return True
        return False

    def check_assign_convert(self, src: GType, dst: GType, src_is_lvalue: bool = True) -> tuple[bool, Optional[str]]:
        """
        Validate assignment and implicit conversion rules (including l-value ref checks).
        Returns (ok, error_code_name_or_None).
        """
        if src.kind == "any" or dst.kind == "any":
            return True, None
        # array -> arrayref<T>
        if dst.tag_char() == "|":
            target = dst.strip_const().inner
            if src.tag_char() == "[" and target is not None and src.strip_const().matches_known_shape(target.strip_const()):
                if not src_is_lvalue:
                    return False, "e_cantTakeAddress"
                return True, None
        # struct -> structref<S>
        if dst.tag_char() == ",":
            target = dst.strip_const().inner
            if src.tag_char() == "<" and target is not None and src.strip_const().matches_known_shape(target.strip_const()):
                if not src_is_lvalue:
                    return False, "e_cantTakeAddress"
                return True, None

        # Bulk copy check: sizeof > 4 -> e_noBulkCopy
        if src.size > 4 or dst.size > 4:
            return False, "e_noBulkCopy"

        if src.matches_known_shape(dst):
            return True, None

        # handle ('h') <-> lowercase handle ('a'..'{' = 97..123)
        if dst.strip_const().mangled == "h" and src.is_handle_lowercase():
            return True, None
        if src.strip_const().mangled == "h" and dst.is_handle_lowercase():
            return True, None

        # null ('.') -> nullable
        if src.mangled == "." and dst.is_nullable():
            return True, None

        if self.can_basic_convert(src, dst):
            return True, None

        return False, "e_noImplicitCast"

    def check_arith_op(self, op: str, lhs: GType, rhs: GType) -> tuple[Optional[GType], Optional[str]]:
        """Type-check arithmetic binary operators (+, -, *, /, %)."""
        if lhs.strip_const().kind == "any" or rhs.strip_const().kind == "any":
            return self.any_type, None
        lt = lhs.strip_const()
        rt = rhs.strip_const()
        if op == "+" and lt.mangled == rt.mangled and lt.mangled in ("s", "x", "p"):
            return lt, None
        if op == "-" and lt.mangled == rt.mangled and lt.mangled == "p":
            return lt, None
        # Numeric arithmetic: byte/int/fixed
        if lt.mangled in ("1", "4", "3") and rt.mangled in ("1", "4", "3"):
            if lt.mangled == "3" or rt.mangled == "3":
                return self.prim("3"), None
            if lt.mangled == "4" or rt.mangled == "4":
                return self.prim("4"), None
            return self.prim("1"), None
        return None, "e_noImplicitCast"

    def check_bitwise_op(self, lhs: GType, rhs: GType) -> tuple[Optional[GType], Optional[str]]:
        """Type-check bitwise binary operators (&, |, ^)."""
        if lhs.kind == "any" or rhs.kind == "any":
            return self.prim("4"), None
        lt = lhs.strip_const()
        rt = rhs.strip_const()
        if lt.mangled != rt.mangled:
            return None, "e_typeMismatch"
        if lt.mangled in ("1", "4"):
            return lt, None
        return None, "e_expectedIntType"

    def check_shift_op(self, lhs: GType, rhs: GType) -> tuple[Optional[GType], Optional[str]]:
        """Type-check bit-shift operators (<<, >>)."""
        if lhs.kind == "any" or rhs.kind == "any":
            return self.prim("4"), None
        lt = lhs.strip_const()
        rt = rhs.strip_const()
        if lt.mangled in ("1", "4") and rt.mangled in ("1", "4"):
            return lt, None
        return None, "e_expectedIntType"

    def check_rel_op(self, lhs: GType, rhs: GType) -> tuple[Optional[GType], Optional[str]]:
        """Type-check relational comparison operators (<, <=, >, >=)."""
        if lhs.kind == "any" or rhs.kind == "any":
            return self.prim("?"), None
        if lhs.strip_const().mangled == "'" and rhs.strip_const().mangled == "'":
            return self.prim("?"), None
        if self.can_basic_convert(lhs, rhs) or self.can_basic_convert(rhs, lhs):
            return self.prim("?"), None
        return None, "e_noImplicitCast"

    def check_eq_op(self, lhs: GType, rhs: GType) -> tuple[Optional[GType], Optional[str]]:
        """Type-check equality comparison operators (==, !=)."""
        if lhs.kind == "any" or rhs.kind == "any":
            return self.prim("?"), None
        if lhs.is_void() or rhs.is_void():
            return None, "e_noImplicitCast"
        if lhs.strip_const().mangled == rhs.strip_const().mangled:
            return self.prim("?"), None
        if self.can_basic_convert(lhs, rhs) or self.can_basic_convert(rhs, lhs):
            return self.prim("?"), None
        # Also allow handle ('h') == lowercase handle
        if (lhs.strip_const().mangled == "h" and rhs.is_handle_lowercase()) or (
            rhs.strip_const().mangled == "h" and lhs.is_handle_lowercase()
        ):
            return self.prim("?"), None
        return None, "e_noImplicitCast"

    def check_logical_op(self, lhs: GType, rhs: GType) -> tuple[Optional[GType], Optional[str]]:
        """Type-check logical operators (&&, ||): both operands must strictly be bool."""
        if lhs.kind == "any" or rhs.kind == "any":
            return self.prim("?"), None
        if lhs.mangled == "?" and rhs.mangled == "?":
            return self.prim("?"), None
        return None, "e_expectedBoolExpr"

    def check_bool_cond(self, expr_type: GType, *, do_while: bool = False) -> tuple[bool, Optional[str]]:
        """Type-check control-flow condition expressions (if/while/do/for)."""
        if expr_type.kind == "any":
            return True, None
        t = expr_type.strip_const()
        # In a do-while node the editor applies the reference check to the body,
        # but still checks the storage size of the condition itself.
        if not do_while and (t.is_func_like() or t.kind in ("arrayref", "structref")):
            return False, "e_expectedBoolExpr"
        if t.could_have_scalar_size():
            return True, None
        return False, "e_expectedBoolExpr"
