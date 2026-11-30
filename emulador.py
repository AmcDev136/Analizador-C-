"""Emulador de la máquina destino (fase 5: ejecución).

Ensambla el texto que produce ensamblador.py y lo ejecuta instrucción por instrucción.

La máquina se parece a un x86 de 16 bits simplificado:
  * Registros AX, BX, CX, DX, SI, DI, BP, SP (CL y AL son alias de CX y AX).
  * Memoria de 65 536 celdas. Cada celda guarda un valor completo (entero, real o cadena),
    así que un arreglo de n elementos ocupa n celdas y p + 1 apunta al siguiente elemento.
  * Sección .data al inicio de la memoria, pila al final (crece hacia abajo).
  * CMP guarda la comparación y SETcc / Jcc la consultan.
  * IN y OUT son los servicios de entrada/salida del sistema (equivalen a cin y cout).
  * CALL a una etiqueta que no existe en el programa busca la rutina en BIBLIOTECA
    (sqrt, pow, abs, max, to_string…): los argumentos están en la pila y el resultado queda en AX.

Uso:
    resultado = ejecutar(texto_asm, entrada="5 3", pedir_entrada=None)
    resultado -> dict(salida, codigo_salida, pasos, traza, error, registros)
"""
import math
import random
import re
import time

REGISTROS = ("AX", "BX", "CX", "DX", "SI", "DI", "BP", "SP")
ALIAS = {"AL": "AX", "BL": "BX", "CL": "CX", "DL": "DX"}
TAM_MEMORIA = 65536
INICIO_DATOS = 16                 # la dirección 0 queda libre (puntero nulo)
LIMITE_PASOS = 1_000_000
SALTOS = {"JMP", "JE", "JZ", "JNE", "JNZ", "JL", "JLE", "JG", "JGE"}


class ErrorEjecucion(Exception):
    pass


def _c_int(texto):
    """Como cin >> int: lee el entero del inicio del texto."""
    m = re.match(r"[+-]?\d+", texto)
    if not m:
        raise ValueError
    return int(m.group()), texto[m.end():]


def _c_double(texto):
    m = re.match(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", texto)
    if not m:
        raise ValueError
    return float(m.group()), texto[m.end():]


def a_texto(v, caracter=False):
    """Formato de cout: enteros tal cual, reales con 6 cifras significativas (%g)."""
    if caracter and isinstance(v, int):
        return chr(v % 0x110000)
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        if math.isnan(v):
            return "nan" if math.copysign(1, v) > 0 else "-nan"
        if math.isinf(v):
            return "inf" if v > 0 else "-inf"
        return "%g" % v
    return str(v)


def _to_string(v):
    return "%f" % v if isinstance(v, float) else str(v)


def _sqrt(x):
    return math.sqrt(x) if x >= 0 else float("nan")


def _log(x):
    return math.log(x) if x > 0 else (float("-inf") if x == 0 else float("nan"))


def _num(f):
    """Convierte el resultado de la biblioteca de C (stoi, stod) o lanza error de ejecución."""
    def g(s):
        try:
            return f(str(s).strip())[0]
        except ValueError:
            raise ErrorEjecucion(f"invalid_argument: no se puede convertir '{s}' a número")
    return g


# nombre -> (número de argumentos, tipo del resultado, función)
BIBLIOTECA = {
    "sqrt": (1, "double", lambda x: _sqrt(float(x))),
    "pow": (2, "double", lambda b, e: float(b) ** float(e)),
    "abs": (1, "?", abs),
    "fabs": (1, "double", lambda x: abs(float(x))),
    "floor": (1, "double", lambda x: float(math.floor(x))),
    "ceil": (1, "double", lambda x: float(math.ceil(x))),
    "round": (1, "double", lambda x: float(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)),
    "trunc": (1, "double", lambda x: float(math.trunc(x))),
    "sin": (1, "double", lambda x: math.sin(x)),
    "cos": (1, "double", lambda x: math.cos(x)),
    "tan": (1, "double", lambda x: math.tan(x)),
    "exp": (1, "double", lambda x: math.exp(x)),
    "log": (1, "double", lambda x: _log(float(x))),
    "log10": (1, "double", lambda x: _log(float(x)) / math.log(10)),
    "max": (2, "?", max),
    "min": (2, "?", min),
    "rand": (0, "int", lambda: random.randint(0, 32767)),
    "srand": (1, "void", lambda s: random.seed(s)),
    "time": (1, "int", lambda _: int(time.time())),
    "to_string": (1, "string", _to_string),
    "stoi": (1, "int", _num(_c_int)),
    "stod": (1, "double", _num(_c_double)),
    "toupper": (1, "int", lambda c: ord(chr(c).upper())),
    "tolower": (1, "int", lambda c: ord(chr(c).lower())),
    "isdigit": (1, "int", lambda c: int(chr(c).isdigit())),
    "isalpha": (1, "int", lambda c: int(chr(c).isalpha())),
}

ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", "'": "'", '"': '"', "a": "\a",
           "b": "\b", "f": "\f", "v": "\v", "?": "?"}


def decodificar(texto):
    """Quita las comillas y traduce las secuencias de escape de C++."""
    cuerpo = texto[1:-1]
    return re.sub(r"\\(.)", lambda m: ESCAPES.get(m.group(1), m.group(1)), cuerpo)


def separar_operandos(s):
    """Divide 'MOV [BP-2], "a, b"' en operandos respetando comillas y corchetes."""
    ops, actual, comilla, prof = [], "", None, 0
    for ch in s:
        if comilla:
            actual += ch
            if ch == comilla and not actual.endswith("\\" + ch):
                comilla = None
        elif ch in "\"'":
            comilla = ch
            actual += ch
        elif ch == "[":
            prof += 1
            actual += ch
        elif ch == "]":
            prof -= 1
            actual += ch
        elif ch == "," and prof == 0:
            ops.append(actual.strip())
            actual = ""
        else:
            actual += ch
    if actual.strip():
        ops.append(actual.strip())
    return ops


def quitar_comentario(linea):
    comilla = None
    for i, ch in enumerate(linea):
        if comilla:
            if ch == comilla and linea[i - 1] != "\\":
                comilla = None
        elif ch in "\"'":
            comilla = ch
        elif ch == ";":
            return linea[:i]
    return linea


class Maquina:
    def __init__(self, texto):
        self.codigo = []          # (mnemónico, operandos, número de línea, texto)
        self.etiquetas = {}       # etiqueta de código -> índice de instrucción
        self.datos = {}           # etiqueta de datos -> dirección
        self.memoria = [0] * TAM_MEMORIA
        self.fin_datos = INICIO_DATOS
        self.ensamblar(texto)

    # ─────────── ensamblado ───────────
    def ensamblar(self, texto):
        seccion = "code"
        for num, cruda in enumerate(texto.splitlines(), 1):
            linea = quitar_comentario(cruda).strip()
            if not linea:
                continue
            if linea.startswith("."):
                pal = linea.split()[0].lower()
                if pal in (".data", ".code"):
                    seccion = pal[1:]
                continue
            if seccion == "data":
                self.dato(linea, num)
                continue
            m = re.match(r"^([A-Za-z_$.@][\w$.@]*)\s*:\s*(.*)$", linea)
            if m:
                self.etiquetas[m.group(1)] = len(self.codigo)
                linea = m.group(2).strip()
                if not linea:
                    continue
            partes = linea.split(None, 1)
            if len(partes) == 2 and partes[1].upper() in ("PROC", "ENDP"):
                if partes[1].upper() == "PROC":
                    self.etiquetas[partes[0]] = len(self.codigo)
                continue
            mnem = partes[0].upper()
            ops = separar_operandos(partes[1]) if len(partes) > 1 else []
            self.codigo.append((mnem, ops, num, linea))
        for mnem, ops, num, linea in self.codigo:
            if mnem in SALTOS and ops and ops[0] not in self.etiquetas:
                raise ErrorEjecucion(f"línea {num}: la etiqueta '{ops[0]}' no existe")
            if mnem == "CALL" and ops and ops[0] not in self.etiquetas and ops[0] not in BIBLIOTECA:
                raise ErrorEjecucion(f"línea {num}: la rutina '{ops[0]}' no existe en el programa "
                                     f"ni en la biblioteca")

    def dato(self, linea, num):
        m = re.match(r"^([A-Za-z_$.@][\w$.@]*)\s+(DB|DW|DD|DQ)\s+(.*)$", linea, re.I)
        if not m:
            raise ErrorEjecucion(f"línea {num}: declaración de datos inválida: {linea}")
        nombre, resto = m.group(1), m.group(3).strip()
        self.datos[nombre] = self.fin_datos
        dup = re.match(r"^(\d+)\s+DUP\s*\((.*)\)$", resto, re.I)
        if dup:
            valores = [self.literal(dup.group(2).strip())] * int(dup.group(1))
        else:
            valores = [self.literal(v) for v in separar_operandos(resto)]
            if len(valores) == 2 and isinstance(valores[0], str) and valores[1] == 0:
                valores = valores[:1]          # "texto", 0 -> una celda con la cadena
        for v in valores:
            self.memoria[self.fin_datos] = v
            self.fin_datos += 1

    def literal(self, s):
        if s[:1] == '"':
            return decodificar(s)
        if s[:1] == "'":
            return ord(decodificar(s))
        if s == "?":
            return 0
        try:
            return int(s, 0)
        except ValueError:
            return float(s)

    # ─────────── operandos ───────────
    def reg(self, nombre):
        n = nombre.upper()
        return ALIAS.get(n, n)

    def es_reg(self, op):
        return self.reg(op) in REGISTROS

    def direccion(self, op):
        dentro = op.strip()[1:-1].replace(" ", "")
        total = 0
        for signo, termino in re.findall(r"([+-]?)([^+-]+)", dentro):
            if self.es_reg(termino):
                v = self.r[self.reg(termino)]
            elif termino in self.datos:
                v = self.datos[termino]
            else:
                v = int(termino, 0)
            total += -v if signo == "-" else v
        if not isinstance(total, int) or not 0 <= total < TAM_MEMORIA:
            raise ErrorEjecucion(f"acceso a memoria inválido (dirección {total})")
        return total

    def leer(self, op):
        if self.es_reg(op):
            return self.r[self.reg(op)]
        if op.startswith("["):
            return self.memoria[self.direccion(op)]
        if op.upper().startswith("OFFSET "):
            return self.datos[op.split(None, 1)[1]]
        return self.literal(op)

    def escribir(self, op, v):
        if self.es_reg(op):
            self.r[self.reg(op)] = v
        elif op.startswith("["):
            self.memoria[self.direccion(op)] = v
        else:
            raise ErrorEjecucion(f"no se puede escribir en '{op}'")

    def push(self, v):
        self.r["SP"] -= 1
        if self.r["SP"] <= self.fin_datos + 32:
            raise ErrorEjecucion("desbordamiento de pila (¿recursión infinita?)")
        self.memoria[self.r["SP"]] = v

    def pop(self):
        v = self.memoria[self.r["SP"]]
        self.r["SP"] += 1
        return v

    # ─────────── entrada ───────────
    def siguiente_texto(self):
        """Devuelve el búfer de entrada sin espacios al inicio, pidiendo más si se acabó."""
        while True:
            self.buffer = self.buffer.lstrip()
            if self.buffer:
                return True
            if self.pedir is None or self.eof:
                return False
            linea = self.pedir()
            if linea is None:
                self.eof = True
                return False
            self.entrada_usada.append(linea)
            self.salida.append(linea + "\n")
            self.buffer = linea + "\n"

    def leer_entrada(self, tipo):
        if not self.siguiente_texto():
            return 0
        try:
            if tipo == "char":
                v, self.buffer = ord(self.buffer[0]), self.buffer[1:]
            elif tipo == "double":
                v, self.buffer = _c_double(self.buffer)
            elif tipo == "string":
                m = re.match(r"\S+", self.buffer)
                v, self.buffer = m.group(), self.buffer[m.end():]
            else:
                v, self.buffer = _c_int(self.buffer)
        except ValueError:
            self.eof = True          # como cin en estado de falla: ya no lee más
            return 0
        return v

    # ─────────── ejecución ───────────
    def ejecutar(self, entrada="", pedir_entrada=None, max_traza=400):
        self.r = {k: 0 for k in REGISTROS}
        self.r["SP"] = self.r["BP"] = TAM_MEMORIA
        self.cmp = (0, 0)
        self.salida, self.traza, self.entrada_usada = [], [], []
        self.buffer, self.pedir, self.eof = entrada or "", pedir_entrada, False
        ip = self.etiquetas.get("_start", 0)
        pasos, error = 0, None
        try:
            while 0 <= ip < len(self.codigo):
                mnem, ops, num, linea = self.codigo[ip]
                pasos += 1
                if pasos > LIMITE_PASOS:
                    raise ErrorEjecucion(f"se superó el límite de {LIMITE_PASOS:,} instrucciones "
                                         f"(¿ciclo infinito?)")
                siguiente = self.paso(mnem, ops, ip)
                if len(self.traza) < max_traza:
                    self.traza.append({"linea": num, "instruccion": linea,
                                       "registros": dict(self.r), "salida": "".join(self.salida)})
                if siguiente == "fin":
                    break
                ip = ip + 1 if siguiente is None else siguiente
        except ErrorEjecucion as ex:
            error = f"línea {num} ({linea}): {ex}"
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as ex:
            error = f"línea {num} ({linea}): {type(ex).__name__}: {ex}"
        return {"salida": "".join(self.salida), "codigo_salida": self.r["AX"], "pasos": pasos,
                "traza": self.traza, "error": error, "registros": dict(self.r),
                "entrada": self.entrada_usada}

    def condicion(self, cc):
        a, b = self.cmp
        return {"E": a == b, "Z": a == b, "NE": a != b, "NZ": a != b, "L": a < b, "LE": a <= b,
                "G": a > b, "GE": a >= b}[cc]

    def paso(self, mnem, ops, ip):
        L, E = self.leer, self.escribir
        if mnem == "MOV":
            E(ops[0], L(ops[1]))
        elif mnem == "LEA":
            E(ops[0], self.direccion(ops[1]))
        elif mnem == "ADD":
            a, b = L(ops[0]), L(ops[1])
            if isinstance(a, str) or isinstance(b, str):
                a = chr(a) if isinstance(a, int) else a
                b = chr(b) if isinstance(b, int) else b
            E(ops[0], a + b)
        elif mnem in ("SUB", "IMUL", "AND", "OR", "XOR", "SHL", "SAR"):
            a, b = L(ops[0]), L(ops[1])
            E(ops[0], {"SUB": lambda: a - b, "IMUL": lambda: a * b, "AND": lambda: a & b,
                       "OR": lambda: a | b, "XOR": lambda: a ^ b, "SHL": lambda: a << b,
                       "SAR": lambda: a >> b}[mnem]())
        elif mnem in ("FADD", "FSUB", "FMUL", "FDIV"):
            a, b = float(L(ops[0])), float(L(ops[1]))
            if mnem == "FDIV":
                if b == 0:
                    v = float("nan") if a == 0 or math.isnan(a) else math.copysign(float("inf"), a) * math.copysign(1, b)
                else:
                    v = a / b
            else:
                v = {"FADD": a + b, "FSUB": a - b, "FMUL": a * b}[mnem]
            E(ops[0], v)
        elif mnem == "IDIV":
            a, b = self.r["AX"], L(ops[0])
            if isinstance(a, float) or isinstance(b, float):
                if b == 0:
                    raise ErrorEjecucion("división entre cero")
                self.r["AX"] = a / b
            else:
                if b == 0:
                    raise ErrorEjecucion("división entre cero")
                q = abs(a) // abs(b) * (1 if (a >= 0) == (b >= 0) else -1)
                self.r["AX"], self.r["DX"] = q, a - q * b
        elif mnem == "NEG":
            E(ops[0], -L(ops[0]))
        elif mnem == "NOT":
            E(ops[0], ~L(ops[0]))
        elif mnem == "CVTSI2SD":
            v = L(ops[0])
            E(ops[0], float(v) if not isinstance(v, str) else v)
        elif mnem == "CVTTSD2SI":
            v = L(ops[0])
            if isinstance(v, float):
                v = int(v) if math.isfinite(v) else -2 ** 31
            E(ops[0], v)
        elif mnem == "CMP":
            self.cmp = (L(ops[0]), L(ops[1]))
        elif mnem.startswith("SET"):
            E(ops[0], 1 if self.condicion(mnem[3:]) else 0)
        elif mnem == "JMP":
            return self.etiquetas[ops[0]]
        elif mnem in SALTOS:
            return self.etiquetas[ops[0]] if self.condicion(mnem[1:]) else None
        elif mnem == "PUSH":
            self.push(L(ops[0]))
        elif mnem == "POP":
            E(ops[0], self.pop())
        elif mnem == "CALL":
            destino = ops[0]
            if destino in self.etiquetas:
                self.push(ip + 1)
                return self.etiquetas[destino]
            n, _, f = BIBLIOTECA[destino]
            args = [self.memoria[self.r["SP"] + k] for k in range(n)]
            res = f(*args)
            if res is not None:
                self.r["AX"] = res
        elif mnem == "RET":
            if self.r["SP"] >= TAM_MEMORIA:
                return "fin"
            return self.pop()
        elif mnem == "OUT":
            self.salida.append(a_texto(L(ops[0]), caracter=len(ops) > 1 and ops[1].lower() == "char"))
        elif mnem == "IN":
            E(ops[0], self.leer_entrada(ops[1].lower() if len(ops) > 1 else "int"))
        elif mnem == "HLT":
            return "fin"
        elif mnem == "NOP":
            pass
        else:
            raise ErrorEjecucion(f"instrucción desconocida '{mnem}'")
        return None


def ensamblar(texto):
    return Maquina(texto)


def ejecutar(texto, entrada="", pedir_entrada=None, max_traza=400):
    """Ensambla y ejecuta. Si el ensamblado falla, devuelve el error sin ejecutar."""
    try:
        m = Maquina(texto)
    except ErrorEjecucion as ex:
        return {"salida": "", "codigo_salida": None, "pasos": 0, "traza": [], "error": str(ex),
                "registros": {}, "entrada": []}
    return m.ejecutar(entrada, pedir_entrada, max_traza)


if __name__ == "__main__":
    import sys
    texto = open(sys.argv[1], encoding="utf-8").read()
    r = ejecutar(texto, entrada=sys.stdin.read() if not sys.stdin.isatty() else "")
    print(r["salida"], end="")
    print(f"\n[{r['pasos']} instrucciones · código de salida {r['codigo_salida']}]"
          + (f"\n[error] {r['error']}" if r["error"] else ""))
