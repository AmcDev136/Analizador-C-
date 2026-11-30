"""Traductor de código intermedio (tres direcciones) a ensamblador (fase 5).

Entrada: el dict que devuelve codigo_intermedio.generar().
Salida:  dict con
    codigo      líneas de ensamblador
    texto       el programa completo (lo ensambla y ejecuta emulador.py)
    bloques     [{"tac": instrucción intermedia, "asm": [líneas generadas]}] para la animación
    avisos      motivos por los que el programa no se puede ejecutar
    ejecutable  True si todo se tradujo
    instrucciones, funciones, cadenas   estadísticas

Modelo de traducción (el clásico de un compilador sencillo, sin asignación de registros):
  * Cada función tiene su marco de pila: PUSH BP / MOV BP, SP / SUB SP, n.
    Los parámetros quedan en [BP+2], [BP+3]…; las variables, arreglos y temporales en [BP-1], [BP-2]…
  * Cada instrucción de tres direcciones carga sus operandos en AX y BX, opera y guarda AX.
  * Los argumentos se apilan de derecha a izquierda, CALL guarda la dirección de regreso,
    quien llama limpia la pila (ADD SP, n) y el resultado regresa en AX.
  * Las variables globales y las cadenas van en .data; _start las inicializa y llama a main.
  * Los enteros usan ADD/SUB/IMUL/IDIV; los reales FADD/FSUB/FMUL/FDIV. Al guardar en una variable
    se convierte con CVTSI2SD (entero -> real) o CVTTSD2SI (real -> entero) cuando hace falta.
"""
import re

from codigo_intermedio import ENTEROS
from emulador import BIBLIOTECA, REGISTROS, ALIAS

TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|\S+')
NOMBRE = re.compile(r"^[A-Za-z_][\w$]*$")
ENTERO = re.compile(r"^-?\d+$")
REAL = re.compile(r"^-?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")
ARITMETICOS = {"+": ("ADD", "FADD"), "-": ("SUB", "FSUB"), "*": ("IMUL", "FMUL"), "/": ("IDIV", "FDIV")}
RELACIONALES = {"<": "SETL", "<=": "SETLE", ">": "SETG", ">=": "SETGE", "==": "SETE", "!=": "SETNE"}
BITS = {"&": "AND", "|": "OR", "^": "XOR", "<<": "SHL", ">>": "SAR"}
OPERADORES = set(ARITMETICOS) | set(RELACIONALES) | set(BITS) | {"%"}
SANGRIA = "    "


def categoria(tipo):
    """Reduce un tipo de C++ a lo que importa para elegir instrucciones."""
    if not tipo:
        return "?"
    t = tipo.strip()
    if t.endswith("*") or t.endswith("[]"):
        return "ptr"
    t = t.rstrip("&").strip()
    if t in ("float", "double", "long double"):
        return "double"
    if t == "string":
        return "string"
    if t in ("char", "unsigned char", "signed char", "wchar_t"):
        return "char"
    if t == "bool":
        return "bool"
    if t in ENTEROS:
        return "int"
    if t == "void":
        return "void"
    return "?"


def tipo_elemento(tipo):
    t = tipo.strip()
    if t.endswith("[]"):
        return t[:-2]
    if t.endswith("*"):
        return t[:-1]
    return "?"


def decodificar_caracter(lit):
    from emulador import decodificar
    return ord(decodificar(lit)[0]) if len(lit) > 2 else 0


class Lugar:
    """Dónde vive un nombre: dirección en memoria, tipo, y si es arreglo o referencia."""

    def __init__(self, direccion, tipo, clase):
        self.direccion = direccion      # "[BP-3]", "[BP+2]" o "[total]"
        self.tipo = tipo
        self.clase = clase              # "variable", "parámetro", "arreglo", "temporal", "global"
        self.arreglo = tipo.endswith("[]")
        self.referencia = tipo.endswith("&")


class Funcion:
    def __init__(self, nombre, tipo):
        self.nombre, self.tipo = nombre, tipo
        self.params = []                # [(nombre, tipo)]
        self.lineas = []                # instrucciones intermedias del cuerpo
        self.lugares = {}


class Traductor:
    def __init__(self, intermedio):
        self.tac = [l for l in intermedio.get("codigo", []) if l.strip()]
        self.avisos = list(dict.fromkeys(intermedio.get("avisos", [])))
        self.funciones = {}
        self.orden = []
        self.globales = {}              # nombre -> Lugar
        self.datos = []                 # líneas de .data
        self.cadenas = {}               # literal -> etiqueta
        self.codigo = []
        self.bloques = []
        self.tipos_temp = {}
        self.pendientes = []            # argumentos (param a) esperando su call
        self.actual = None

    # ─────────── recolección ───────────
    def recolectar(self):
        inicio = []
        f = None
        for linea in self.tac:
            s = linea.strip()
            m = re.match(r"^func (\S+) : (.+)$", s)
            if m:
                f = Funcion(m.group(1), m.group(2))
                self.funciones[f.nombre] = f
                self.orden.append(f)
                continue
            if s.startswith("end func"):
                f = None
                continue
            m = re.match(r"^param (\S+) : (.+)$", s)
            if m and f is not None:
                f.params.append((m.group(1), m.group(2)))
                continue
            (f.lineas if f is not None else inicio).append(s)
        return inicio

    def etiqueta_dato(self, nombre):
        return f"_{nombre}" if nombre.upper() in REGISTROS or nombre.upper() in ALIAS else nombre

    def declarar_global(self, nombre, tipo, tam=None):
        etq = self.etiqueta_dato(nombre)
        if tam is not None:
            tipo = tipo + "[]"
            self.datos.append(f"{etq:<12} DW {tam} DUP(0)    ; {tipo[:-2]} {nombre}[{tam}]")
        else:
            directiva = "DQ 0.0" if categoria(tipo) == "double" else "DW 0"
            self.datos.append(f"{etq:<12} {directiva:<16}; {tipo} {nombre}")
        self.globales[nombre] = Lugar(f"[{etq}]", tipo, "global")

    def preparar_globales(self, inicio):
        for s in inicio:
            m = re.match(r"^var (\S+) : (.+)$", s)
            if m:
                self.declarar_global(m.group(1), m.group(2))
                continue
            m = re.match(r"^array (\S+)\[(\d+)\] : (.+)$", s)
            if m:
                self.declarar_global(m.group(1), m.group(3), int(m.group(2)))
                continue
            dest = self.destino(s)
            if dest and re.match(r"^t\d+$", dest) and dest not in self.globales:
                self.declarar_global(dest, "?")

    def preparar_marco(self, f):
        """Asigna a cada nombre de la función su celda relativa a BP."""
        for k, (nombre, tipo) in enumerate(f.params):
            f.lugares[nombre] = Lugar(f"[BP+{k + 2}]", tipo, "parámetro")
        desplazamiento = 0
        for s in f.lineas:
            m = re.match(r"^var (\S+) : (.+)$", s)
            m2 = re.match(r"^array (\S+)\[(\d+)\] : (.+)$", s)
            if m and m.group(1) not in f.lugares:
                desplazamiento += 1
                f.lugares[m.group(1)] = Lugar(f"[BP-{desplazamiento}]", m.group(2), "variable")
            elif m2 and m2.group(1) not in f.lugares:
                desplazamiento += int(m2.group(2))
                f.lugares[m2.group(1)] = Lugar(f"[BP-{desplazamiento}]", m2.group(3) + "[]", "arreglo")
            else:
                dest = self.destino(s)
                if dest and re.match(r"^t\d+$", dest) and dest not in f.lugares:
                    desplazamiento += 1
                    f.lugares[dest] = Lugar(f"[BP-{desplazamiento}]", "?", "temporal")
        return desplazamiento

    @staticmethod
    def destino(s):
        m = re.match(r"^(\*?[A-Za-z_][\w$]*)(\[[^\]]*\])?\s=\s", s)
        return m.group(1) if m and not m.group(2) and not m.group(1).startswith("*") else None

    # ─────────── utilidades de emisión ───────────
    def emitir(self, instr, comentario=""):
        linea = SANGRIA + instr
        if comentario:
            linea = f"{linea:<30}; {comentario}"
        self.codigo.append(linea)
        if self.bloques:
            self.bloques[-1]["asm"].append(linea.strip())

    def nuevo_bloque(self, tac, asm):
        """Agrupa las líneas de ensamblador que salen de una instrucción intermedia."""
        self.bloques.append({"tac": tac, "asm": list(asm), "ini": len(self.codigo) - len(asm)})

    def no_soportado(self, motivo, secundario=False):
        """Marca el programa como no ejecutable. Los avisos secundarios (consecuencia de otro
        ya reportado por el código intermedio, como un operando '?') no se repiten."""
        repetido = any(a == motivo or a.endswith(": " + motivo) for a in self.avisos)
        if not repetido and not (secundario and self.avisos):
            self.avisos.append(motivo)
        self.emitir("NOP", f"[no soportado] {motivo}")

    def lugar(self, nombre):
        if self.actual is not None and nombre in self.actual.lugares:
            return self.actual.lugares[nombre]
        return self.globales.get(nombre)

    def cadena(self, lit):
        if lit not in self.cadenas:
            etq = f"str{len(self.cadenas) + 1}"
            self.cadenas[lit] = etq
            self.datos.append(f"{etq:<12} DB {lit}, 0")
        return self.cadenas[lit]

    def tipo_de(self, op):
        """Categoría estática de un operando simple."""
        if ENTERO.match(op):
            return "int"
        if REAL.match(op):
            return "double"
        if op.startswith('"'):
            return "string"
        if op.startswith("'"):
            return "char"
        if op in ("true", "false"):
            return "bool"
        if re.match(r"^t\d+$", op) and (self.actual, op) in self.tipos_temp:
            return self.tipos_temp[(self.actual, op)]
        lug = self.lugar(op)
        if lug is None:
            return "?"
        return "ptr" if lug.arreglo else categoria(lug.tipo)

    # ─────────── carga y almacenamiento ───────────
    def base_arreglo(self, nombre, reg="SI"):
        """Deja en reg la dirección del primer elemento (arreglo local/global o puntero)."""
        lug = self.lugar(nombre)
        if lug is None:
            self.no_soportado(f"'{nombre}' no está declarado como arreglo o puntero", secundario=True)
            return "?"
        if lug.arreglo:
            self.emitir(f"LEA {reg}, {lug.direccion}", f"dirección de {nombre}[0]")
            return tipo_elemento(lug.tipo)
        self.emitir(f"MOV {reg}, {lug.direccion}", f"{nombre} (puntero)")
        return tipo_elemento(lug.tipo)

    def direccion_elemento(self, lv):
        """'a[i]' -> SI apunta al elemento. Devuelve el tipo del elemento."""
        m = re.match(r"^([A-Za-z_][\w$]*)\[(.+)\]$", lv)
        nombre, indice = m.group(1), m.group(2)
        self.cargar("CX", indice)
        t = self.base_arreglo(nombre)
        self.emitir("ADD SI, CX", f"&{nombre}[{indice}]")
        return t

    def cargar(self, reg, op):
        """Emite las instrucciones que dejan el valor de op en reg. Devuelve su categoría."""
        if ENTERO.match(op) or REAL.match(op):
            self.emitir(f"MOV {reg}, {op}")
            return self.tipo_de(op)
        if op in ("true", "false"):
            self.emitir(f"MOV {reg}, {1 if op == 'true' else 0}", op)
            return "bool"
        if op.startswith("'"):
            self.emitir(f"MOV {reg}, {decodificar_caracter(op)}", op)
            return "char"
        if op.startswith('"'):
            self.emitir(f"MOV {reg}, [{self.cadena(op)}]", op if len(op) < 24 else op[:20] + '…"')
            return "string"
        if op.startswith("&"):
            destino = op[1:]
            if "[" in destino:
                t = self.direccion_elemento(destino)
                self.emitir(f"MOV {reg}, SI")
                return "ptr"
            lug = self.lugar(destino)
            if lug is None:
                self.no_soportado(f"'{destino}' no está declarado")
                return "?"
            if lug.referencia:
                self.emitir(f"MOV {reg}, {lug.direccion}", f"&{destino} (ya es una dirección)")
            else:
                self.emitir(f"LEA {reg}, {lug.direccion}", f"&{destino}")
            return "ptr"
        if op.startswith("*"):
            self.cargar("SI", op[1:])
            self.emitir(f"MOV {reg}, [SI]", op)
            lug = self.lugar(op[1:])
            return categoria(tipo_elemento(lug.tipo)) if lug else "?"
        if "[" in op:
            t = self.direccion_elemento(op)
            self.emitir(f"MOV {reg}, [SI]", op)
            return categoria(t)
        lug = self.lugar(op)
        if lug is None:
            self.no_soportado(f"'{op}' no se puede traducir", secundario=True)
            return "?"
        if lug.arreglo:
            self.emitir(f"LEA {reg}, {lug.direccion}", f"{op} (dirección del arreglo)")
            return "ptr"
        if lug.referencia:
            self.emitir(f"MOV SI, {lug.direccion}", f"{op} (referencia)")
            self.emitir(f"MOV {reg}, [SI]")
            return categoria(lug.tipo)
        self.emitir(f"MOV {reg}, {lug.direccion}", op)
        return self.tipo_de(op)

    def convertir(self, reg, origen, destino):
        if destino == "double" and origen in ("int", "char", "bool"):
            self.emitir(f"CVTSI2SD {reg}", "entero -> real")
        elif destino in ("int", "char") and origen == "double":
            self.emitir(f"CVTTSD2SI {reg}", "real -> entero (trunca)")
        elif destino == "bool" and origen not in ("bool", "?"):
            self.emitir(f"CMP {reg}, 0")
            self.emitir(f"SETNE {reg}", "a bool (0 o 1)")

    def guardar(self, lv, origen, reg="AX"):
        """Guarda reg en el lugar lv ('x', 'a[i]' o '*p'), convirtiendo al tipo del destino."""
        if lv.startswith("*"):
            lug = self.lugar(lv[1:])
            self.convertir(reg, origen, categoria(tipo_elemento(lug.tipo)) if lug else "?")
            self.cargar("SI", lv[1:])
            self.emitir(f"MOV [SI], {reg}", lv)
            return
        if "[" in lv:
            m = re.match(r"^([A-Za-z_][\w$]*)\[", lv)
            lug = self.lugar(m.group(1))
            self.convertir(reg, origen, categoria(tipo_elemento(lug.tipo)) if lug else "?")
            self.direccion_elemento(lv)
            self.emitir(f"MOV [SI], {reg}", lv)
            return
        lug = self.lugar(lv)
        if lug is None:
            self.no_soportado(f"'{lv}' no se puede traducir", secundario=True)
            return
        if lug.clase == "temporal" or (lug.clase == "global" and lug.tipo == "?"):
            previo = self.tipos_temp.get((self.actual, lv))
            if previo and previo != origen and "double" in (previo, origen):
                origen = "double"
            self.tipos_temp[(self.actual, lv)] = origen
        elif lug.referencia:
            self.convertir(reg, origen, categoria(lug.tipo))
            self.emitir(f"MOV SI, {lug.direccion}", f"{lv} (referencia)")
            self.emitir(f"MOV [SI], {reg}")
            return
        else:
            self.convertir(reg, origen, categoria(lug.tipo))
        self.emitir(f"MOV {lug.direccion}, {reg}", lv)

    # ─────────── instrucciones ───────────
    def traducir_linea(self, s):
        if s.startswith("# no soportado:"):
            self.no_soportado(s.split(":", 1)[1].strip())
            return
        if re.match(r"^(var|array) ", s):
            return                               # ya tiene su celda en el marco
        m = re.match(r"^([A-Za-z_][\w$]*):$", s)
        if m:
            self.codigo.append(f"{m.group(1)}:")
            self.bloques[-1]["asm"].append(f"{m.group(1)}:")
            return
        m = re.match(r"^goto (\S+)$", s)
        if m:
            self.emitir(f"JMP {m.group(1)}")
            return
        m = re.match(r"^(ifFalse|if) (.+) goto (\S+)$", s)
        if m:
            self.cargar("AX", m.group(2))
            self.emitir("CMP AX, 0")
            self.emitir(f"{'JE' if m.group(1) == 'ifFalse' else 'JNE'} {m.group(3)}")
            return
        m = re.match(r"^param (.+)$", s)
        if m:
            self.pendientes.append(m.group(1))
            return
        m = re.match(r"^return(?: (.+))?$", s)
        if m:
            if m.group(1):
                t = self.cargar("AX", m.group(1))
                self.convertir("AX", t, categoria(self.actual.tipo) if self.actual else "?")
            self.emitir(f"JMP fin_{self.actual.nombre}" if self.actual else "HLT")
            return
        m = re.match(r"^print (.+)$", s)
        if m:
            t = self.cargar("AX", m.group(1))
            self.emitir("OUT AX, char" if t == "char" else "OUT AX", "cout <<")
            return
        m = re.match(r"^read (.+)$", s)
        if m:
            t = self.tipo_lugar(m.group(1))
            self.emitir(f"IN AX, {t if t in ('double', 'char', 'string') else 'int'}", "cin >>")
            self.guardar(m.group(1), t)
            return
        m = re.match(r"^(\*?[A-Za-z_][\w$]*(?:\[[^\]]+\])?) = (.+)$", s)
        if m:
            self.asignacion(m.group(1), m.group(2))
            return
        self.no_soportado(f"instrucción intermedia '{s}'")

    def tipo_lugar(self, lv):
        nombre = re.match(r"^\*?([A-Za-z_][\w$]*)", lv).group(1)
        lug = self.lugar(nombre)
        if lug is None:
            return "?"
        if lv.startswith("*") or "[" in lv:
            return categoria(tipo_elemento(lug.tipo))
        return categoria(lug.tipo)

    def asignacion(self, dest, rhs):
        m = re.match(r"^call (\S+), (\d+)$", rhs)
        if m:
            self.llamada(dest, m.group(1), int(m.group(2)))
            return
        m = re.match(r"^\(([^)]+)\) (.+)$", rhs)
        if m:
            t = self.cargar("AX", m.group(2))
            destino = categoria(m.group(1))
            self.convertir("AX", t, destino)
            self.guardar(dest, destino)
            return
        partes = TOKEN.findall(rhs)
        if "?" in partes:
            self.no_soportado(f"expresión no traducible en '{dest} = {rhs}'", secundario=True)
            return
        lug = self.lugar(dest)
        if len(partes) == 1 and partes[0].startswith("&") and lug is not None and lug.referencia:
            self.cargar("AX", partes[0])         # ligar la referencia: la celda guarda la dirección
            self.emitir(f"MOV {lug.direccion}, AX", f"{dest} se liga a {partes[0][1:]}")
        elif len(partes) == 1:
            self.guardar(dest, self.cargar("AX", partes[0]))
        elif len(partes) == 2 and partes[0] in ("-", "!", "~"):
            t = self.cargar("AX", partes[1])
            if partes[0] == "-":
                self.emitir("NEG AX")
            elif partes[0] == "~":
                self.emitir("NOT AX")
            else:
                self.emitir("CMP AX, 0")
                self.emitir("SETE AX", "!")
                t = "bool"
            self.guardar(dest, t)
        elif len(partes) == 3 and partes[1] in OPERADORES:
            self.binaria(dest, partes[0], partes[1], partes[2])
        else:
            self.no_soportado(f"instrucción intermedia '{dest} = {rhs}'")

    def binaria(self, dest, a, op, b):
        ta = self.cargar("AX", a)
        tb = self.cargar("BX", b)
        if op in ARITMETICOS:
            entero, real = ARITMETICOS[op]
            if "string" in (ta, tb) and op == "+":
                self.emitir("ADD AX, BX", "concatenación")
                t = "string"
            elif "double" in (ta, tb):
                if ta != "double":
                    self.convertir("AX", ta, "double")
                if tb != "double":
                    self.convertir("BX", tb, "double")
                self.emitir(f"{real} AX, BX")
                t = "double"
            elif op == "/":
                self.emitir("IDIV BX", "AX = AX / BX (entero)")
                t = "int" if "?" not in (ta, tb) else "?"
            else:
                self.emitir(f"{entero} AX, BX")
                t = "ptr" if "ptr" in (ta, tb) else ("?" if "?" in (ta, tb) else "int")
        elif op == "%":
            self.emitir("IDIV BX", "DX = AX % BX")
            self.emitir("MOV AX, DX")
            t = "int"
        elif op in RELACIONALES:
            self.emitir("CMP AX, BX")
            self.emitir(f"{RELACIONALES[op]} AX", f"AX = (a {op} b)")
            t = "bool"
        else:
            if op in ("<<", ">>"):
                self.emitir("MOV CX, BX")
                self.emitir(f"{BITS[op]} AX, CL")
            else:
                self.emitir(f"{BITS[op]} AX, BX")
            t = "int"
        self.guardar(dest, t)

    def llamada(self, dest, nombre, n):
        args = self.pendientes[len(self.pendientes) - n:] if n else []
        del self.pendientes[len(self.pendientes) - n:]
        f = self.funciones.get(nombre)
        tipos = []
        if f is None and nombre not in BIBLIOTECA:
            self.no_soportado(f"la función '{nombre}' no está definida ni en la biblioteca")
            return
        if f is None and BIBLIOTECA[nombre][0] != n:
            self.no_soportado(f"'{nombre}' de la biblioteca con {n} argumentos")
            return
        for j, a in enumerate(args):              # ya vienen de derecha a izquierda
            k = n - 1 - j
            t = self.cargar("AX", a)
            tipos.append(t)
            if f is not None and k < len(f.params):
                self.convertir("AX", t, categoria(f.params[k][1]))
            self.emitir("PUSH AX", f"argumento {k + 1}")
        self.emitir(f"CALL {nombre}", "biblioteca" if f is None else "")
        if n:
            self.emitir(f"ADD SP, {n}", "quita los argumentos")
        if f is not None:
            t = categoria(f.tipo)
        else:
            t = BIBLIOTECA[nombre][1]
            if t == "?":
                t = "double" if "double" in tipos else (tipos[0] if tipos else "?")
        if t != "void":
            self.guardar(dest, t)
        else:
            self.tipos_temp[(self.actual, dest)] = "void"

    # ─────────── programa completo ───────────
    def traducir(self):
        inicio = self.recolectar()
        self.preparar_globales(inicio)
        if "main" not in self.funciones:
            self.avisos.append("el programa no tiene función main")

        # _start: inicializa las globales y llama a main
        self.codigo += ["", "_start:"]
        self.nuevo_bloque("inicio del programa", ["_start:"])
        for s in inicio:
            if re.match(r"^(var|array) ", s):
                continue
            self.nuevo_bloque(s, [])
            self.codigo.append(f"{SANGRIA}; {s}")
            self.traducir_linea(s)
        self.nuevo_bloque("llamar a main", [])
        self.emitir("CALL main")
        self.emitir("HLT", "fin del programa; el código de salida queda en AX")

        for f in self.orden:
            self.actual = f
            celdas = self.preparar_marco(f)
            self.codigo += ["", f"; ───── func {f.nombre} : {f.tipo} ─────"]
            for nombre, lug in f.lugares.items():
                if lug.arreglo:
                    tam = next(int(x.group(1)) for x in (re.match(rf"^array {re.escape(nombre)}\[(\d+)\]", s)
                                                         for s in f.lineas) if x)
                    lo = int(lug.direccion[4:-1])
                    self.codigo.append(f";   [BP-{lo}]..[BP-{lo - tam + 1}]  {nombre}[{tam}] : {lug.tipo[:-2]}")
                else:
                    desc = "temporal" if lug.clase == "temporal" else f"{lug.tipo}  ({lug.clase})"
                    self.codigo.append(f";   {lug.direccion:<8} {nombre} : {desc}")
            self.codigo.append(f"{f.nombre} PROC")
            self.nuevo_bloque(f"func {f.nombre} : {f.tipo}", [f"{f.nombre} PROC"])
            self.emitir("PUSH BP", "prólogo: guarda el marco anterior")
            self.emitir("MOV BP, SP")
            if celdas:
                self.emitir(f"SUB SP, {celdas}", f"{celdas} celdas para variables y temporales")
            for s in f.lineas:
                self.nuevo_bloque(s, [])
                if not re.match(r"^[A-Za-z_][\w$]*:$", s):
                    self.codigo.append(f"{SANGRIA}; {s}")
                self.traducir_linea(s)
            self.nuevo_bloque(f"end func {f.nombre}", [])
            if f.nombre == "main":
                self.emitir("MOV AX, 0", "main sin return devuelve 0")
            self.codigo.append(f"fin_{f.nombre}:")
            self.bloques[-1]["asm"].append(f"fin_{f.nombre}:")
            self.emitir("MOV SP, BP", "epílogo")
            self.emitir("POP BP")
            self.emitir("RET")
            self.codigo.append(f"{f.nombre} ENDP")
        self.actual = None

        encabezado = ["; Programa traducido desde el código intermedio de tres direcciones",
                      "; Máquina destino: emulador.py (x86 simplificado, una celda por valor)", "",
                      ".data"] + [SANGRIA + d for d in self.datos] + ["", ".code"]
        codigo = encabezado + self.codigo
        for k, b in enumerate(self.bloques):   # rango de líneas (1-based) de cada bloque en el texto final
            fin = self.bloques[k + 1]["ini"] if k + 1 < len(self.bloques) else len(self.codigo)
            b["linea_ini"], b["linea_fin"] = b.pop("ini") + len(encabezado) + 1, fin + len(encabezado)
        instrucciones = sum(1 for l in codigo if l.startswith(SANGRIA) and not l.strip().startswith(";")
                            and not l.strip()[:1] in ("", ".") and not re.match(r"^\s+\S+\s+D[BWQ]\s", l))
        return {"codigo": codigo, "texto": "\n".join(codigo), "bloques": self.bloques,
                "avisos": self.avisos, "ejecutable": not self.avisos,
                "instrucciones": instrucciones, "funciones": len(self.orden), "cadenas": len(self.cadenas)}


def traducir(intermedio):
    """API pública de la fase de ensamblador."""
    return Traductor(intermedio or {}).traducir()
