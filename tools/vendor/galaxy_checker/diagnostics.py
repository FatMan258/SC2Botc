from __future__ import annotations
from dataclasses import dataclass, asdict, field
from typing import Optional

# Standard Galaxy compiler error codes (0x20070002 .. 0x2007008a) with English and Chinese diagnostics.
ERROR_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "unknown_mod_parents": (
        "Mounted package has no dependency metadata",
        "请提供含 DocumentInfo 的相应模组或补齐构建目录中的父依赖记录。",
    ),
    "unresolved_mod_dependency": (
        "Mod dependency could not be resolved",
        "请核对 DocumentInfo 中的模组声明及本地库目录。战网模组还需核对区服、版本和私有库登记，可用 --candownload 获取公开版本。",
    ),
    "unresolved_external": (
        "Declaration unavailable in the loaded Galaxy sources",
        "先补齐缺失的库并重查，再判断此名称是否拼错。",
    ),
    "unresolved_function_declaration": (
        "No visible declaration for this function at the call site",
        "调用处未找到可见的函数声明。请检查函数名，并确认前置依赖已提供、声明在调用前可见。",
    ),
    "missing_static_function_body": (
        "File-private function declared but no definition found in its file",
        "已找到 static 函数声明。请在声明所在的同一份 Galaxy 文件中提供函数体。",
    ),
    "unregistered_native_call": (
        "This native declaration does not register a callable engine function",
        "已看到 native 声明，但引擎未注册此函数。请检查 native 名称和所用的引擎版本。",
    ),
    "e_identiferTruncated": (
        "Identifier too long (truncated at 255 characters)",
        "标识符过长（超过 255 字符上限），请缩短变量或函数名。",
    ),
    "e_internalGalaxyError": (
        "Internal Galaxy compiler error",
        "Galaxy 编译器内部错误（通常是无效的控制流或 AST 结构）。",
    ),
    "e_mangleOverflow": (
        "Type name mangling overflow",
        "类型签名过长导致名称修饰溢出，请简化嵌套数组或函数签名。",
    ),
    "e_stateStackOverflow": (
        "Parser state stack overflow (nesting too deep)",
        "语法嵌套过深导致分析栈溢出，请拆分表达式或代码块。",
    ),
    "e_syntaxError": (
        "Syntax error",
        "语法错误。注意 Galaxy 特殊限制：所有局部变量必须在函数体最顶部声明；if/while/for 语句体必须使用花括号 { }；不支持裸表达式语句。",
    ),
    "e_noMemory": (
        "Out of compiler memory",
        "编译器内存不足。",
    ),
    "e_badLValue": (
        "Expression is not a valid l-value (cannot be assigned to)",
        "赋值左侧不是有效的左值（只能对非 const 变量、数组元素或结构体成员赋值）。",
    ),
    "e_badParameterType": (
        "Invalid parameter type (arrays and structs cannot be passed by value)",
        "无效的函数参数类型：Galaxy 不允许按值传递数组或结构体，请改用 arrayref<T> 或 structref<S>。",
    ),
    "e_cantFindInclude": (
        "Cannot find included Galaxy script file",
        "找不到 include 指定的 .galaxy 文件，请检查路径或通过 --include-dir 指定库目录。",
    ),
    "e_cantTakeAddress": (
        "Cannot create reference (arrayref/structref) to non-lvalue expression",
        "无法对非左值表达式创建 arrayref/structref 引用，请先存入变量。",
    ),
    "e_constAssigned": (
        "Cannot assign to a const variable",
        "不能修改 const 常量变量。",
    ),
    "e_constInitRequired": (
        "const variable must be initialized at declaration",
        "const 常量在声明时必须提供初始值。",
    ),
    "e_constNotAllowedHere": (
        "const qualifier not allowed here or non-constant initializer for const primitive",
        "此处不允许使用 const，或 const 基础类型（bool/byte/char/fixed/int）必须用编译期常量初始化。",
    ),
    "e_derefNotPointer": (
        "Cannot dereference non-pointer type",
        "不能对非引用类型解引用。",
    ),
    "e_expectedArrayIndex": (
        "Expected array index expression",
        "缺少数组下标表达式。",
    ),
    "e_expectedBoolExpr": (
        "Expected boolean expression",
        "期望布尔表达式。注意 Galaxy 中 && 和 || 两侧必须严格为 bool 类型，不能直接写 int 或 unit。",
    ),
    "e_expectedCloseBrace": (
        "Expected closing brace '}'",
        "缺少右花括号 '}'。",
    ),
    "e_expectedComma": (
        "Expected comma ','",
        "缺少逗号 ','。",
    ),
    "e_expectedConstExpr": (
        "Expected compile-time constant expression (e.g. for array size)",
        "期望编译期常量表达式（数组长度必须是正整数常量或 const int）。",
    ),
    "e_expectedExpr": (
        "Expected expression",
        "缺少表达式。",
    ),
    "e_expectedFieldName": (
        "Expected struct field name",
        "期望结构体字段名。",
    ),
    "e_expectedFieldType": (
        "Expected struct field type",
        "期望结构体字段类型。",
    ),
    "e_expectedFuncBody": (
        "Expected function body '{ ... }' or ';'",
        "函数声明后缺少函数体 '{ ... }' 或分号 ';'。",
    ),
    "e_expectedInclude": (
        "Expected string literal path after 'include'",
        "include 关键字后必须跟双引号字符串路径，例如 include \"TriggerLibs/natives\"（无需分号）。",
    ),
    "e_expectedIntType": (
        "Expected integer type (int or byte) for bitwise/shift operator",
        "位运算（& | ^）和移位运算（<< >>）的操作数必须是 int 或 byte 类型。",
    ),
    "e_expectedLeftParen": (
        "Expected '('",
        "缺少左括号 '('。",
    ),
    "e_expectedNativeName": (
        "Expected native function name",
        "native 声明缺少函数名（或该名称未注册为引擎原生函数）。",
    ),
    "e_expectedOpenBrace": (
        "Expected '{' (Galaxy requires braces for function/if/while/for/do bodies)",
        "缺少左花括号 '{'（Galaxy 中 if/else/while/for/do 语句块必须加花括号）。",
    ),
    "e_expectedParams": (
        "Expected parameter list",
        "期望函数参数列表。",
    ),
    "e_expectedRefArray": (
        "arrayref<T> requires a typedef'd array type",
        "arrayref<T> 的尖括号内必须是已 typedef 的数组类型。",
    ),
    "e_expectedRefFunc": (
        "funcref<F> requires a declared function name",
        "funcref<F> 的尖括号内必须是已声明的函数名。",
    ),
    "e_expectedRefStruct": (
        "structref<S> requires a declared struct type",
        "structref<S> 的尖括号内必须是已声明的 struct 类型名。",
    ),
    "e_expectedReturn": (
        "Non-void function must return a value on all code paths",
        "非 void 函数缺少 return 返回值（所有执行路径都必须返回匹配类型的值）。",
    ),
    "e_expectedRightParen": (
        "Expected ')'",
        "缺少右括号 ')'。",
    ),
    "e_expectedSemicolon": (
        "Expected semicolon ';'",
        "缺少分号 ';'。",
    ),
    "e_expectedStructIdent": (
        "Expected struct identifier",
        "struct 关键字后缺少结构体名称。",
    ),
    "e_expectedType": (
        "Expected type name",
        "期望类型名。",
    ),
    "e_expectedTypedefIdent": (
        "Expected new identifier for typedef",
        "typedef 缺少新的类型别名。",
    ),
    "e_expectedTypedefType": (
        "Expected source type for typedef",
        "typedef 缺少源类型。",
    ),
    "e_expectedUnusedFuncName": (
        "Function name already used by another symbol (variable/typedef)",
        "函数名已被其他符号（变量或类型名）占用。",
    ),
    "e_expectedUnusedGlobalName": (
        "Global variable name already declared",
        "全局变量名已存在，不能重复声明。",
    ),
    "e_globalsTooLarge": (
        "Global variables exceed maximum memory limit",
        "全局变量总内存超出限制。",
    ),
    "e_illegalArraySize": (
        "Array size must be a positive integer (> 0)",
        "数组长度必须是大于 0 的正整数常量。",
    ),
    "e_illegalCharacter": (
        "Illegal character or invalid character literal",
        "非法字符或无效字符字面量。",
    ),
    "e_illegalEscapeSeq": (
        "Illegal escape sequence in string or char literal",
        "字符串或字符字面量中的转义序列非法（仅支持 \\\" \\' \\? \\\\ \\a \\b \\f \\n \\r \\t \\v \\xHH \\OOO）。",
    ),
    "e_illegalIndex": (
        "Array index must be of type 'int'",
        "数组下标必须是 int 类型（不支持 fixed/byte 等其他类型直接作为下标）。",
    ),
    "e_illegalOctal": (
        "Illegal digit in octal integer literal",
        "八进制整数字面量中包含非法数字（只能包含 0-7）。",
    ),
    "e_localsTooLarge": (
        "Local variables in function exceed 32767 bytes limit",
        "单个函数内的局部变量总大小超过 32767 字节上限。",
    ),
    "e_nativeMismatch": (
        "Native function signature does not match SC2 engine definition",
        "native 函数声明的返回值或参数列表与星际2引擎内置签名不匹配。",
    ),
    "e_newlineConst": (
        "Unclosed string or character literal (newline in constant)",
        "字符串或字符常量未闭合（字面量中不能直接换行）。",
    ),
    "e_noBulkCopy": (
        "Bulk copy of arrays or structs (> 4 bytes) is not supported in Galaxy",
        "Galaxy 不支持数组或结构体的整体赋值/返回（大于 4 字节的类型必须逐字段赋值或使用引用）。",
    ),
    "e_noForwardSupport": (
        "Forward declaration of structs is not supported in Galaxy",
        "Galaxy 不支持结构体前向声明（struct Foo;），必须直接给出完整定义。",
    ),
    "e_noImplicitCast": (
        "No implicit type conversion available",
        "无法隐式类型转换。常见错误：fixed 不能隐式转为 int（需用 FixedToInt）；string/text/int 之间不能隐式转换。",
    ),
    "e_noNestedFunc": (
        "Nested function or funcref-of-funcref is not supported",
        "不支持嵌套函数或将 funcref 作为 funcref 的参数类型。",
    ),
    "e_noNestedStruct": (
        "Nested struct definitions or duplicate struct fields are not allowed",
        "不允许嵌套定义 struct 或重复定义结构体。",
    ),
    "e_notArray": (
        "Subscript operator '[]' applied to non-array type",
        "对非数组（且非 arrayref）类型使用了下标运算符 []。",
    ),
    "e_notFunction": (
        "Call operator '()' applied to non-function expression",
        "对非函数（且非 funcref）符号使用了函数调用 ()。",
    ),
    "e_notStruct": (
        "Member access '.' applied to non-struct type",
        "对非结构体（且非 structref）类型使用了成员访问 '.'。",
    ),
    "e_notStructField": (
        "Struct does not have the referenced field",
        "结构体中不存在该成员变量。",
    ),
    "e_noVoidVars": (
        "Variables, struct fields, and parameters cannot have type 'void'",
        "变量、结构体成员或函数参数不能声明为 void 类型。",
    ),
    "e_numericOverflow": (
        "Integer literal overflows 32-bit signed integer (max 2147483647)",
        "整数字面量超出 32 位有符号整数上限（0x7FFFFFFF / 2147483647）。",
    ),
    "e_oldStyleDimension": (
        "C-style array dimension after identifier is not allowed in Galaxy (use 'int[10] a;' instead of 'int a[10];')",
        "Galaxy 不支持 C 风格数组声明 'int a[10];'，必须把维度写在类型后面：'int[10] a;'！",
    ),
    "e_paramCountMismatch": (
        "Wrong number of arguments in function call",
        "函数调用的参数数量与声明不匹配。",
    ),
    "e_paramTypeMismatch": (
        "Argument type does not match parameter type",
        "函数调用的实参类型与形参类型不匹配（且无法隐式转换）。",
    ),
    "e_prototypeMismatch": (
        "Function definition does not match its earlier prototype declaration",
        "函数定义与先前的函数原型声明（返回类型或参数列表）不一致。",
    ),
    "e_callbackMismatch": (
        "Callback signature mismatch",
        "回调函数签名不匹配。",
    ),
    "e_redefinedField": (
        "Duplicate field name in struct",
        "结构体中存在重复的字段名。",
    ),
    "e_redefinedFuncName": (
        "Function name already defined (redefinition or conflicts with native)",
        "函数名已定义（重复实现或与 native 函数重名）。",
    ),
    "e_redefinedParam": (
        "Duplicate parameter or local variable name in function",
        "函数参数或局部变量名重复。",
    ),
    "e_registerUsageOverflow": (
        "Expression too complex (register usage overflow)",
        "表达式过于复杂导致编译器寄存器溢出。",
    ),
    "e_requireStruct": (
        "Member access '.' requires a struct or structref on the left-hand side",
        "成员访问 '.' 左侧必须是 struct 或 structref 类型。",
    ),
    "e_scriptTooLarge": (
        "Compiled script bytecode exceeds 8 MB limit",
        "编译后的脚本字节码超过 8 MB 限制。",
    ),
    "e_tooManyFunctions": (
        "Too many functions defined",
        "定义的函数总数超过上限。",
    ),
    "e_typecastError": (
        "Invalid type conversion / reference cast",
        "无效的类型转换或引用转换。",
    ),
    "e_typeMismatch": (
        "Type mismatch in operator or expression",
        "运算符两侧操作数类型不匹配（例如位运算两侧类型不同，或对非 int/fixed 使用一元负号）。",
    ),
    "e_undefFunction": (
        "Function declared but no definition found in the loaded sources",
        "已找到函数声明，但本次加载的源码中未找到函数体。请检查是否已提供包含实现的依赖，或补上函数定义。",
    ),
    "e_unexpectedBreak": (
        "'break' statement outside of a loop",
        "break 语句只能出现在 while / for / do-while 循环体内。",
    ),
    "e_unexpectedComment": (
        "C-style block comment '/* ... */' is not supported in Galaxy (use '//' line comments)",
        "Galaxy 不支持块注释 '/* ... */'，请改用单行注释 '//'！",
    ),
    "e_unexpectedContinue": (
        "'continue' statement outside of a loop",
        "continue 语句只能出现在 while / for / do-while 循环体内。",
    ),
    "e_unexpectedDirective": (
        "Preprocessor directives ('#include', '#define', etc.) are not supported in Galaxy",
        "Galaxy 不支持 '#' 预处理指令（如 #include / #define），引入文件请用 include \"路径\"（无 # 号）。",
    ),
    "e_unexpectedGoto": (
        "'goto' is not supported in Galaxy",
        "Galaxy 不支持 goto 语句。",
    ),
    "e_unexpectedNew": (
        "'new' operator is not supported in Galaxy",
        "Galaxy 不支持 new 运算符（无动态堆分配）。",
    ),
    "e_unexpectedOperator": (
        "Operators '++' and '--' are not supported in Galaxy (use '+= 1' / '-= 1')",
        "Galaxy 不支持自增/自减运算符 '++' 和 '--'，请改用 'x += 1' 或 'x -= 1'！",
    ),
    "e_unexpectedReturn": (
        "Void function cannot return a value",
        "void 函数不能返回表达式值（请只写 'return;'）。",
    ),
    "e_unexpectedSign": (
        "'signed' and 'unsigned' qualifiers are not supported in Galaxy",
        "Galaxy 不支持 signed / unsigned 类型修饰符。",
    ),
    "e_unexpectedSwitch": (
        "'switch' statement is not supported in Galaxy (use 'if / else if / else')",
        "Galaxy 不支持 switch 语句，请改用 if / else if / else！",
    ),
    "e_unreachableCode": (
        "Unreachable code after return/break/continue",
        "警告：return / break / continue 之后存在不可达代码。",
    ),
    "e_noGlobalMemory": (
        "Global variable storage exceeds 16 MB limit",
        "全局变量总大小超过 16 MB 上限。",
    ),
    "e_errorParsingStruct": (
        "Error parsing struct definition",
        "解析 struct 定义时出错。",
    ),
    "e_errorParsingFunction": (
        "Error parsing function definition",
        "解析函数定义时出错。",
    ),
    "e_errorParsingParameter": (
        "Error parsing function parameter",
        "解析函数参数时出错。",
    ),
    "e_errorNativeReturnType": (
        "Error parsing native function return type",
        "解析 native 函数返回类型时出错。",
    ),
    "e_errorFuncOrVar": (
        "Error parsing function or variable declaration",
        "解析函数或变量声明时出错。",
    ),
    "e_errorNativeFunc": (
        "Error parsing native function declaration",
        "解析 native 函数声明时出错。",
    ),
    "e_errorInitializingVar": (
        "Error initializing variable",
        "解析变量初始化表达式时出错。",
    ),
    "e_expectedTypedefSemicolon": (
        "Expected ';' at end of typedef declaration",
        "typedef 声明末尾缺少分号 ';'。",
    ),
    "e_expectedStructSemicolon": (
        "Expected ';' after struct definition",
        "struct 定义末尾缺少分号 ';'。",
    ),
    "e_expectedNativeSemicolon": (
        "Expected ';' at end of native declaration",
        "native 声明末尾缺少分号 ';'。",
    ),
    "e_expectedReturnSemicolon": (
        "Expected ';' at end of return statement",
        "return 语句末尾缺少分号 ';'。",
    ),
    "e_expectedForSemicolon": (
        "Expected ';' inside 'for' header",
        "for 循环头中缺少分号 ';'。",
    ),
    "e_expectedDoWhileSemicolon": (
        "Expected ';' after 'do { ... } while (...)'",
        "do-while 语句末尾缺少分号 ';'。",
    ),
    "e_expectedStructOpenBrace": (
        "Expected '{' to open struct body",
        "struct 名称后缺少左花括号 '{'。",
    ),
    "e_noDataRefGlobals": (
        "arrayref<T> and structref<S> cannot be used as globals, struct fields, or function return types",
        "arrayref<T> 和 structref<S> 不能作为全局变量、结构体字段或函数返回值（仅可用于函数参数或局部变量）。",
    ),
    "e_unableParseFixed": (
        "Fixed-point literal out of range (32-bit 20.12 signed fixed: -524288.0 to 524287.99975)",
        "警告：fixed 定点数字面量超出范围（32位 20.12 有符号定点数，约 -524288.0 ~ 524287.99975）。",
    ),
}


@dataclass
class Diagnostic:
    severity: str          # "error" or "warning"
    code: str              # Galaxy error code name, e.g. "e_oldStyleDimension"
    code_id: Optional[int] # None for a checker-only diagnostic
    file: str
    line: int
    column: int
    message: str
    hint_zh: str
    detail: Optional[str] = None
    source_line: Optional[str] = None
    category: str = "source"  # source | dependency | context | generation
    reason: Optional[str] = None  # Specific cause when retaining an original Galaxy diagnostic code
    trigger_object: Optional[str] = None  # TriggerData object that emitted this generated Galaxy line

    def to_dict(self) -> dict:
        d = asdict(self)
        if d["detail"] is None:
            del d["detail"]
        if d["source_line"] is None:
            del d["source_line"]
        if d["reason"] is None:
            del d["reason"]
        if d["trigger_object"] is None:
            del d["trigger_object"]
        return d

    def format_human(self) -> str:
        loc = f"{self.file}:{self.line}:{self.column}"
        extra = f" ({self.detail})" if self.detail else ""
        out = f"[{self.severity.upper()}][{self.category}] {loc}: {self.code} - {self.message}{extra}"
        if self.source_line is not None:
            out += f"\n    | {self.source_line}"
            if self.column > 0:
                out += f"\n    | {' ' * (self.column - 1)}^"
        if self.hint_zh:
            out += f"\n    -> {self.hint_zh}"
        if self.trigger_object:
            out += f"\n    [Triggers] {self.trigger_object}"
        return out


@dataclass
class CheckResult:
    ok: bool
    file: str
    errors: list[Diagnostic]
    warnings: list[Diagnostic]
    stats: dict
    verified: bool = False
    status: str = "failed"  # "frontend_ok" | "incomplete" | "failed"
    dependencies: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)
    source: dict = field(default_factory=dict)

    def editor_verification_boundaries(self) -> dict:
        """Explicitly report what remains outside local simulation and requires SC2Editor."""
        always = [
            {
                "id": "jump_offset_bounds",
                "reason": "16-bit bytecode relative jump offset overflow (e_jumpOutOfBounds) requires full VM codegen.",
                "reason_zh": "16 位字节码跳转相对偏移越界（e_jumpOutOfBounds）依赖完整虚拟机代码生成，需在编辑器中验证。",
            },
            {
                "id": "bytecode_size_limit_8mb",
                "reason": "Final compiled bytecode 8 MB size cap (e_scriptTooLarge) requires full VM codegen.",
                "reason_zh": "最终编译字节码 8 MB 体积上限（e_scriptTooLarge）依赖完整字节码编码，需在编辑器中验证。",
            },
            {
                "id": "runtime_game_data",
                "reason": "GameLink / CatalogFieldPath / UserData / placed object IDs are not validated against runtime XML data.",
                "reason_zh": "GameLink、CatalogFieldPath、UserData 及地图摆放对象 ID 不做运行时数据表存在性校验。",
            },
        ]
        triggered = []
        tg = self.source.get("trigger_generation", {})
        if tg.get("session_generated_names"):
            count = len(tg["session_generated_names"])
            triggered.append({
                "id": "session_generated_names",
                "count": count,
                "reason": f"{count} unnamed trigger object(s) used deterministic fallback identifiers; SC2Editor generates random 16-letter names per session.",
                "reason_zh": f"有 {count} 个无名触发器对象使用了确定性 16 字母占位名；SC2Editor 每次会话会随机生成名称。",
            })
        if tg.get("status") == "saved_fallback":
            triggered.append({
                "id": "saved_fallback",
                "reason": "Trigger generation could not complete; checker verified the saved script snapshot instead of current Triggers edits.",
                "reason_zh": "触发器重建未完成，本次仅检查了包内已保存的脚本快照，当前 GUI 改动需在编辑器验证。",
            })
        official = self.dependencies.get("official_libraries") or {}
        missing_mods = len(official.get("unmapped", ()))
        unknown_parents = official.get("unknown_parents", ())
        if unknown_parents:
            triggered.append({
                "id": "unknown_dependency_parents", "count": len(unknown_parents),
                "reason": "Mounted packages have unknown parent dependencies.",
                "reason_zh": "已挂载包缺少父依赖记录，无法确认传递依赖完整性。",
            })
        if missing_mods:
            triggered.append({
                "id": "unmounted_dependencies",
                "count": missing_mods,
                "reason": f"{missing_mods} declared mod dependency/dependencies are unavailable locally.",
                "reason_zh": f"有 {missing_mods} 个声明的模组依赖本地未挂载或未缓存，跨模组符号需在编辑器中核验。",
            })
        if any(w.code == "function_outside_context" for w in self.warnings):
            triggered.append({
                "id": "function_outside_context",
                "reason": "One or more context-sensitive GUI functions (e.g. Picked Unit) were called outside their required ancestor loop.",
                "reason_zh": "存在脱离上下文的触发器函数调用（如在 PickEachUnitInGroup 外使用 Picked Unit），编辑器会发出警告并生成非法声明。",
            })
        return {
            "always_require_editor": always,
            "triggered_in_this_run": triggered,
        }

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "verified": self.verified,
            "status": self.status,
            "file": self.file,
            "source": self.source,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "errors": [e.to_dict() for e in self.errors],
            "warnings": [w.to_dict() for w in self.warnings],
            "dependencies": self.dependencies,
            "coverage": self.coverage,
            "editor_verification_boundaries": self.editor_verification_boundaries(),
            "stats": self.stats,
        }
