"""Generador de código intermedio de tres direcciones para el compilador C++.

Entrada: Nodo raíz producido por sintactico.py (después de léxico, sintaxis y semántica sin errores).
Salida:  dict con
    codigo      lista de instrucciones (una por línea)
    texto       las mismas instrucciones unidas con saltos de línea
    temporales  cuántos temporales tN se usaron
    avisos      construcciones que no se pueden traducir (clases, vector, etc.)

Formato de las instrucciones (ensamblador.py las lee tal cual):

    func nombre : tipo          inicio de función            end func nombre
    param x : tipo              parámetro formal             var x : tipo     variable
    array a[5] : tipo           arreglo                      L1:              etiqueta
    x = a                       copia                        x = a op b       operación binaria
    x = op a                    unaria (-, !, ~)             x = (tipo) a     conversión
    x = a[i]    a[i] = x        acceso a arreglo             x = &a  x = &a[i]  x = *p  *p = x
    ifFalse a goto L            if a goto L                  goto L
    param a                     argumento                    x = call f, n    llamada
    return      return a        print a                      read x
"""
import re

ENTEROS ={"int", "long", "short", "unsigned", "signed", "size_t", "long long", "unsigned int",
           "unsigned long", "unsigned long long", "long int", "short int", "unsigned short", "long long int"}
ESCALARES = ENTEROS | {"char", "bool", "float", "double", "long double", "string", "auto", "void",
                       "unsigned char", "signed char", "wchar_t"}
TAMANOS = {"char": 1, "bool": 1, "short": 2, "int": 4, "float": 4, "long": 8, "long long": 8,
           "double": 8, "size_t": 8}
FLUJOS = {"cout", "cerr", "clog", "cin"}


def normalizar_tipo(t, parametro=False):
    """'const std::string&' -> 'string', 'int[]' -> 'int*', 'int&' se conserva (referencia)."""
    t = " ".join(t.replace("std::", "").split())
    const = t.startswith("const ")
    if const:
        t = t[6:]
    t = t.replace(" *", "*").replace(" &", "&")
    if t.endswith("[]"):
        t = t[:-2] + "*"
    if t.endswith("&") and not t.endswith("&&") and const:
        t = t[:-1]                      # const T& se pasa por valor
    return t.strip()


def tipo_base(t):
    return t.rstrip("*&").strip()


def es_escalar(t):
    return tipo_base(t) in ESCALARES


class GeneradorCodigoIntermedio:
    def __init__(self):
        self.codigo = []
        self.temp = 0
        self.etiqueta = 0
        self.pila_ciclos = []       # (etiqueta de continue, etiqueta de break)
        self.avisos = []
        self.macros = {}            # #define N 5, enumeradores
        self.firmas = {}            # nombre -> [[(tipo, valor_por_defecto), ...], ...]
        self.nombres_funcion = {}   # (nombre, aridad) -> etiqueta en el código intermedio
        self.ambitos = [{}]         # pila de ámbitos: nombre del programa -> nombre en el código
        self.declarados = {}        # nombres usados dentro de la función actual -> tipo
        self.arreglos = {}          # nombre -> tamaño
        self.funcion = None

    # ─────────── utilidades ───────────
    def nuevo_temp(self):
        self.temp += 1
        return f"t{self.temp}"

    def nueva_etiqueta(self, prefijo="L"):
        self.etiqueta += 1
        return f"{prefijo}{self.etiqueta}"

    def emitir(self, instruccion):
        self.codigo.append(instruccion)

    def aviso(self, nodo, texto):
        msg = f"línea {nodo.linea}: {texto}" if getattr(nodo, "linea", 0) else texto
        if msg not in self.avisos:
            self.avisos.append(msg)
        self.emitir(f"  # no soportado: {texto}")

    def buscar(self, nombre):
        for amb in reversed(self.ambitos):
            if nombre in amb:
                return amb[nombre]
        return None

    def declarar(self, nombre, tipo):
        """Registra una variable en el ámbito actual; renombra si oculta a otra (x -> x_2)."""
        unico = nombre
        oculta = any(nombre in a for a in self.ambitos[1:])     # otra local visible con ese nombre
        if self.funcion is not None and (oculta or self.declarados.get(nombre, tipo) != tipo):
            k = 2
            while f"{nombre}_{k}" in self.declarados:
                k += 1
            unico = f"{nombre}_{k}"
        self.ambitos[-1][nombre] = unico
        if self.funcion is not None:
            self.declarados[unico] = tipo
        return unico

    def generar(self, arbol):
        self.visitar_programa(arbol)
        return {"codigo": self.codigo, "texto": "\n".join(self.codigo), "temporales": self.temp,
                "avisos": self.avisos}

    # ─────────── nivel superior ───────────
    def visitar_programa(self, nodo):
        self.registrar_firmas(nodo)
        for hijo in nodo.hijos:
            t = hijo.tipo
            if t == "Función":
                self.visitar_funcion(hijo)
            elif t == "DeclaraciónGlobal":
                self.visitar_declaracion(hijo)
            elif t in ("Directiva", "DirectivaUsing", "UsingNamespace", "Prototipo", "Enumeración",
                       "DeclaraciónVacía"):
                pass
            elif t in ("Clase", "Estructura", "Unión", "Método", "Constructor", "Destructor",
                       "Plantilla", "EspacioNombres", "Typedef"):
                self.aviso(hijo, f"{t.lower()} '{hijo.valor}' (solo se traducen funciones y variables)")

    def registrar_firmas(self, nodo):
        for h in nodo.hijos:
            if h.tipo == "Directiva" and h.valor.startswith("define "):
                partes = h.valor.split(None, 2)
                if len(partes) == 3 and " " not in partes[2].strip():
                    self.macros[partes[1]] = self.literal_texto(partes[2].strip())
            elif h.tipo == "Enumeración":
                valor = 0
                for e in (x for x in h.preorden() if x.tipo == "Enumerador"):
                    if e.hijos and e.hijos[0].tipo == "LiteralEntero":
                        valor = int(self.literal_texto(e.hijos[0].valor))
                    self.macros[e.valor] = str(valor)
                    valor += 1
            elif h.tipo in ("Función", "Prototipo") and "::" not in h.valor:
                params = []
                for ps in (x for x in h.hijos if x.tipo == "Parámetros"):
                    for p in (x for x in ps.hijos if x.tipo == "Parámetro"):
                        tipo = next((x.valor for x in p.hijos if x.tipo == "Tipo"), "int")
                        defecto = next((x for x in p.hijos if x.tipo != "Tipo"), None)
                        params.append((normalizar_tipo(tipo + ("&" if p.valor.startswith("&") else "")),
                                       defecto))
                lista = self.firmas.setdefault(h.valor, [])
                if all(len(f) != len(params) for f in lista):
                    lista.append(params)
                elif h.tipo == "Función":
                    lista[[len(f) for f in lista].index(len(params))] = params
        for nombre, lista in self.firmas.items():
            for params in lista:
                etiqueta = nombre if len(lista) == 1 else f"{nombre}${len(params)}"
                self.nombres_funcion[(nombre, len(params))] = etiqueta

    def literal_texto(self, v):
        """Normaliza literales numéricos: 10u -> 10, 0x1F -> 31, 3.5f -> 3.5."""
        s = v.strip()
        if s[:1] in "\"'":
            return s
        base = s.rstrip("uUlL")
        try:
            return str(int(base, 0))
        except ValueError:
            pass
        try:
            float(s.rstrip("fFlL"))
            return s.rstrip("fFlL")
        except ValueError:
            return s

    def visitar_funcion(self, nodo):
        if not any(h.tipo == "Bloque" for h in nodo.hijos):
            return  # los prototipos no generan instrucciones
        if "::" in nodo.valor:
            self.aviso(nodo, f"método '{nodo.valor}' (las clases no se traducen a ensamblador)")
            return
        tipo = normalizar_tipo(next((h.valor for h in nodo.hijos if h.tipo == "Tipo"), "int"))
        params = [p for ps in nodo.hijos if ps.tipo == "Parámetros" for p in ps.hijos if p.tipo == "Parámetro"]
        nombre = self.nombres_funcion.get((nodo.valor, len(params)), nodo.valor)
        self.funcion, self.declarados = nombre, {}
        self.ambitos.append({})
        self.emitir(f"\nfunc {nombre} : {tipo}")
        for p in params:
            t = normalizar_tipo(next((x.valor for x in p.hijos if x.tipo == "Tipo"), "int")
                                + ("&" if p.valor.startswith("&") else ""))
            if not es_escalar(t):
                self.aviso(p, f"parámetro '{p.valor}' de tipo {t}")
            self.emitir(f"  param {self.declarar(p.valor.lstrip('*&') or '_', t)} : {t}")
        cuerpo = next(h for h in nodo.hijos if h.tipo == "Bloque")
        self.visitar_bloque(cuerpo, nuevo_ambito=False)
        self.ambitos.pop()
        self.emitir(f"end func {nombre}")
        self.funcion = None

    # ─────────── sentencias ───────────
    def visitar_bloque(self, nodo, nuevo_ambito=True):
        if nuevo_ambito:
            self.ambitos.append({})
        for h in nodo.hijos:
            self.visitar_sentencia(h)
        if nuevo_ambito:
            self.ambitos.pop()

    def visitar_sentencia(self, n):
        t = n.tipo
        if t == "Bloque":
            self.visitar_bloque(n)
        elif t in ("DeclaraciónVariable", "DeclaraciónGlobal"):
            self.visitar_declaracion(n)
        elif t == "SentenciaExpresión":
            if n.hijos:
                self.expresion(n.hijos[0], valor_usado=False)
        elif t == "Return":
            self.emitir("  return" if not n.hijos else f"  return {self.expresion(n.hijos[0])}")
        elif t == "If":
            self.generar_if(n)
        elif t == "While":
            self.generar_while(n)
        elif t == "DoWhile":
            self.generar_do(n)
        elif t == "For":
            self.generar_for(n)
        elif t == "ForRango":
            self.generar_for_rango(n)
        elif t == "Break":
            if self.pila_ciclos:
                self.emitir(f"  goto {self.pila_ciclos[-1][1]}")
        elif t == "Continue":
            ciclo = next((c for c in reversed(self.pila_ciclos) if c[0] is not None), None)
            if ciclo:
                self.emitir(f"  goto {ciclo[0]}")
        elif t == "Switch":
            self.generar_switch(n)
        elif t in ("SentenciaVacía", "DeclaraciónVacía"):
            pass
        else:
            self.aviso(n, f"sentencia '{t}'")

    def visitar_declaracion(self, n):
        tipo = normalizar_tipo(next((h.valor for h in n.hijos if h.tipo == "Tipo"), "auto"))
        for v in (h for h in n.hijos if h.tipo == "Variable"):
            marcas = v.valor[:len(v.valor) - len(v.valor.lstrip("*&"))]
            t = normalizar_tipo(tipo + marcas)
            dims = [h for h in v.hijos if h.tipo == "Dimensión"]
            inicial = next((h for h in v.hijos if h.tipo != "Dimensión"), None)
            if not es_escalar(t):
                self.aviso(v, f"variable '{v.valor.lstrip('*&')}' de tipo {t}")
                continue
            if dims:
                self.declarar_arreglo(v, t, dims, inicial)
                continue
            nombre = self.declarar(v.valor.lstrip("*&"), t)
            self.emitir(f"  var {nombre} : {t}")
            if inicial is None:
                continue
            if inicial.tipo in ("ListaInicialización", "Argumentos"):
                if len(inicial.hijos) != 1:
                    if inicial.hijos:
                        self.aviso(inicial, f"inicialización con lista de '{nombre}'")
                    else:
                        self.emitir(f"  {nombre} = 0")
                    continue
                inicial = inicial.hijos[0]
            if t.endswith("&"):
                self.emitir(f"  {nombre} = {self.direccion(inicial)}")
            else:
                self.emitir(f"  {nombre} = {self.expresion(inicial)}")

    def declarar_arreglo(self, v, t, dims, inicial):
        nombre_src = v.valor.lstrip("*&")
        if len(dims) > 1:
            self.aviso(v, f"arreglo de varias dimensiones '{nombre_src}'")
            return
        valores = inicial.hijos if inicial is not None and inicial.tipo == "ListaInicialización" else []
        if inicial is not None and inicial.tipo != "ListaInicialización":
            self.aviso(inicial, f"inicialización de '{nombre_src}' con cadena")
            return
        tam = None
        if dims[0].hijos:
            tam = self.constante(dims[0].hijos[0])
        elif valores:
            tam = len(valores)
        if tam is None or tam < 1:
            self.aviso(v, f"arreglo '{nombre_src}' sin tamaño constante")
            return
        nombre = self.declarar(nombre_src, t + "[]")
        self.arreglos[nombre] = tam
        self.emitir(f"  array {nombre}[{tam}] : {t}")
        for i, x in enumerate(valores):
            self.emitir(f"  {nombre}[{i}] = {self.expresion(x)}")

    def constante(self, n):
        if n.tipo == "LiteralEntero":
            return int(self.literal_texto(n.valor))
        if n.tipo == "Identificador" and n.valor in self.macros:
            try:
                return int(self.macros[n.valor])
            except ValueError:
                return None
        if n.tipo == "Binaria" and len(n.hijos) == 2:
            a, b = self.constante(n.hijos[0]), self.constante(n.hijos[1])
            if a is not None and b is not None:
                return {"+": a + b, "-": a - b, "*": a * b}.get(n.valor)
        return None

    def generar_if(self, n):
        cond = next((h for h in n.hijos if h.tipo == "Condición"), None)
        cuerpo = [h for h in n.hijos if h.tipo != "Condición"]
        sino = next((h for h in cuerpo if h.tipo == "Else"), None)
        entonces = next((h for h in cuerpo if h.tipo != "Else"), None)
        l_else = self.nueva_etiqueta()
        l_fin = self.nueva_etiqueta() if sino else None
        self.emitir(f"  ifFalse {self.expresion(cond.hijos[0])} goto {l_else}")
        if entonces:
            self.visitar_sentencia(entonces)
        if sino:
            self.emitir(f"  goto {l_fin}")
            self.emitir(f"{l_else}:")
            for h in sino.hijos:
                self.visitar_sentencia(h)
            self.emitir(f"{l_fin}:")
        else:
            self.emitir(f"{l_else}:")

    def generar_while(self, n):
        ini, fin = self.nueva_etiqueta(), self.nueva_etiqueta()
        cond, cuerpo = n.hijos[0], n.hijos[1]
        self.emitir(f"{ini}:")
        self.emitir(f"  ifFalse {self.expresion(cond.hijos[0])} goto {fin}")
        self.pila_ciclos.append((ini, fin))
        self.visitar_sentencia(cuerpo)
        self.pila_ciclos.pop()
        self.emitir(f"  goto {ini}")
        self.emitir(f"{fin}:")

    def generar_do(self, n):
        ini, l_cond, fin = self.nueva_etiqueta(), self.nueva_etiqueta(), self.nueva_etiqueta()
        cuerpo, cond = n.hijos[0], n.hijos[1]
        self.emitir(f"{ini}:")
        self.pila_ciclos.append((l_cond, fin))
        self.visitar_sentencia(cuerpo)
        self.pila_ciclos.pop()
        self.emitir(f"{l_cond}:")
        self.emitir(f"  if {self.expresion(cond.hijos[0])} goto {ini}")
        self.emitir(f"{fin}:")

    def generar_for(self, n):
        if len(n.hijos) < 4:
            return
        init, cond, inc, cuerpo = n.hijos[:4]
        self.ambitos.append({})
        for h in init.hijos:
            if h.tipo == "DeclaraciónVariable":
                self.visitar_sentencia(h)
            else:
                self.expresion(h, valor_usado=False)
        l_cond, l_inc, l_fin = self.nueva_etiqueta(), self.nueva_etiqueta(), self.nueva_etiqueta()
        self.emitir(f"{l_cond}:")
        if cond.hijos:
            self.emitir(f"  ifFalse {self.expresion(cond.hijos[0])} goto {l_fin}")
        self.pila_ciclos.append((l_inc, l_fin))
        self.visitar_sentencia(cuerpo)
        self.pila_ciclos.pop()
        self.emitir(f"{l_inc}:")
        for h in inc.hijos:
            self.expresion(h, valor_usado=False)
        self.emitir(f"  goto {l_cond}")
        self.emitir(f"{l_fin}:")
        self.ambitos.pop()

    def generar_for_rango(self, n):
        """for (T x : arreglo)  ->  recorrido con un índice temporal."""
        tipo_n, rango, cuerpo = n.hijos[0], n.hijos[1], n.hijos[2]
        arr = self.buscar(rango.valor) if rango.tipo == "Identificador" else None
        if arr not in self.arreglos:
            self.aviso(n, "for de rango sobre algo que no es un arreglo de tamaño conocido")
            return
        self.ambitos.append({})
        t = normalizar_tipo(tipo_n.valor)
        if tipo_base(t) == "auto":
            t = tipo_base(self.declarados.get(arr, "auto[]")[:-2]) + ("&" if t.endswith("&") else "")
        x = self.declarar(n.valor, t)
        i = self.nuevo_temp()
        l_cond, l_inc, l_fin = self.nueva_etiqueta(), self.nueva_etiqueta(), self.nueva_etiqueta()
        self.emitir(f"  var {x} : {t}")
        self.emitir(f"  {i} = 0")
        self.emitir(f"{l_cond}:")
        c = self.nuevo_temp()
        self.emitir(f"  {c} = {i} < {self.arreglos[arr]}")
        self.emitir(f"  ifFalse {c} goto {l_fin}")
        self.emitir(f"  {x} = &{arr}[{i}]" if t.endswith("&") else f"  {x} = {arr}[{i}]")
        self.pila_ciclos.append((l_inc, l_fin))
        self.visitar_sentencia(cuerpo)
        self.pila_ciclos.pop()
        self.emitir(f"{l_inc}:")
        self.emitir(f"  {i} = {i} + 1")
        self.emitir(f"  goto {l_cond}")
        self.emitir(f"{l_fin}:")
        self.ambitos.pop()

    def generar_switch(self, n):
        if not n.hijos:
            return
        valor = self.expresion(n.hijos[0].hijos[0])
        fin = self.nueva_etiqueta()
        casos = [(h, self.nueva_etiqueta("CASE")) for h in n.hijos[1:]]
        defecto = next((lab for h, lab in casos if h.tipo == "Default"), fin)
        for h, lab in casos:
            if h.tipo == "Case" and h.hijos:
                c = self.nuevo_temp()
                self.emitir(f"  {c} = {valor} == {self.expresion(h.hijos[0])}")
                self.emitir(f"  if {c} goto {lab}")
        self.emitir(f"  goto {defecto}")
        self.pila_ciclos.append((None, fin))     # break sale del switch; continue no aplica
        self.ambitos.append({})
        for h, lab in casos:
            self.emitir(f"{lab}:")
            for st in (h.hijos[1:] if h.tipo == "Case" else h.hijos):
                self.visitar_sentencia(st)
        self.ambitos.pop()
        self.pila_ciclos.pop()
        self.emitir(f"{fin}:")

    # ─────────── expresiones ───────────
    def nombre(self, valor):
        v = valor[5:] if valor.startswith("std::") else valor
        if v == "endl":
            return '"\\n"'
        if self.buscar(v) is None and v in self.macros:
            return self.macros[v]
        return self.buscar(v) or v

    def es_flujo(self, n):
        while n.tipo == "Binaria" and n.valor in ("<<", ">>") and n.hijos:
            n = n.hijos[0]
        return n.tipo == "Identificador" and n.valor.replace("std::", "") in FLUJOS

    def lvalor(self, n):
        """Texto de un lugar asignable: 'x', 'a[t3]' o '*p'."""
        if n.tipo == "Identificador":
            return self.nombre(n.valor)
        if n.tipo == "Índice" and len(n.hijos) == 2:
            base = n.hijos[0]
            if base.tipo != "Identificador":
                self.aviso(n, "índice sobre una expresión que no es un nombre (p. ej. matriz[i][j])")
                return "?"
            return f"{self.nombre(base.valor)}[{self.expresion(n.hijos[1])}]"
        if n.tipo == "Desreferencia" and n.hijos:
            return f"*{self.expresion(n.hijos[0])}"
        self.aviso(n, f"asignación a '{n.tipo}'")
        return "?"

    def cargar(self, lv):
        if lv[:1] == "*" or "[" in lv:
            t = self.nuevo_temp()
            self.emitir(f"  {t} = {lv}")
            return t
        return lv

    def direccion(self, n):
        lv = self.lvalor(n)
        if lv.startswith("*"):
            return lv[1:]
        t = self.nuevo_temp()
        self.emitir(f"  {t} = &{lv}")
        return t

    def expresion(self, n, valor_usado=True):
        t, hijos = n.tipo, n.hijos
        if t == "Identificador":
            return self.nombre(n.valor)
        if t in ("LiteralEntero", "LiteralFlotante"):
            return self.literal_texto(n.valor)
        if t == "LiteralCadena":         # "hola " "mundo" -> "hola mundo"
            partes = re.findall(r'"((?:[^"\\]|\\.)*)"', n.valor)
            return '"' + "".join(partes) + '"' if len(partes) > 1 else n.valor
        if t == "LiteralCarácter":
            return n.valor
        if t == "LiteralBooleano":
            return n.valor
        if t == "LiteralNulo":
            return "0"
        if t == "Binaria" and len(hijos) == 2:
            op = n.valor
            if op in ("<<", ">>") and self.es_flujo(n):
                flujo = self.expresion(hijos[0])
                if op == "<<":
                    self.emitir(f"  print {self.expresion(hijos[1])}")
                else:
                    self.emitir(f"  read {self.lvalor(hijos[1])}")
                return flujo
            if op in ("&&", "||", "and", "or"):
                return self.logica(n, "&&" if op in ("&&", "and") else "||")
            if op == ",":
                self.expresion(hijos[0], valor_usado=False)
                return self.expresion(hijos[1])
            a, b = self.expresion(hijos[0]), self.expresion(hijos[1])
            tmp = self.nuevo_temp()
            self.emitir(f"  {tmp} = {a} {op} {b}")
            return tmp
        if t == "Asignación" and len(hijos) == 2:
            lv = self.lvalor(hijos[0])
            der = self.expresion(hijos[1])
            if n.valor == "=":
                self.emitir(f"  {lv} = {der}")
                return lv if "[" not in lv and not lv.startswith("*") else der
            actual = self.cargar(lv)
            tmp = self.nuevo_temp()
            self.emitir(f"  {tmp} = {actual} {n.valor[:-1]} {der}")
            self.emitir(f"  {lv} = {tmp}")
            return tmp
        if t == "Unaria" and hijos:
            op = n.valor
            if op in ("++", "--"):
                lv = self.lvalor(hijos[0])
                if "[" not in lv and not lv.startswith("*"):
                    self.emitir(f"  {lv} = {lv} {op[0]} 1")
                    return lv
                actual, tmp = self.cargar(lv), self.nuevo_temp()
                self.emitir(f"  {tmp} = {actual} {op[0]} 1")
                self.emitir(f"  {lv} = {tmp}")
                return tmp
            x = self.expresion(hijos[0])
            if op == "+":
                return x
            tmp = self.nuevo_temp()
            self.emitir(f"  {tmp} = {'!' if op == 'not' else '~' if op == 'compl' else op} {x}")
            return tmp
        if t == "Postfijo" and hijos:
            lv = self.lvalor(hijos[0])
            simple = "[" not in lv and not lv.startswith("*")
            if not valor_usado and simple:
                self.emitir(f"  {lv} = {lv} {n.valor[0]} 1")
                return lv
            viejo = self.nuevo_temp()
            self.emitir(f"  {viejo} = {lv}")
            if simple:
                self.emitir(f"  {lv} = {viejo} {n.valor[0]} 1")
            else:
                nuevo = self.nuevo_temp()
                self.emitir(f"  {nuevo} = {viejo} {n.valor[0]} 1")
                self.emitir(f"  {lv} = {nuevo}")
            return viejo
        if t == "Desreferencia" and hijos:
            return self.cargar(f"*{self.expresion(hijos[0])}")
        if t == "Dirección" and hijos:
            return self.direccion(hijos[0])
        if t == "Índice" and len(hijos) == 2:
            return self.cargar(self.lvalor(n))
        if t == "Llamada" and len(hijos) >= 2:
            return self.llamada(n)
        if t == "Ternario" and len(hijos) == 3:
            tmp, falso, fin = self.nuevo_temp(), self.nueva_etiqueta(), self.nueva_etiqueta()
            self.emitir(f"  ifFalse {self.expresion(hijos[0])} goto {falso}")
            self.emitir(f"  {tmp} = {self.expresion(hijos[1])}")
            self.emitir(f"  goto {fin}")
            self.emitir(f"{falso}:")
            self.emitir(f"  {tmp} = {self.expresion(hijos[2])}")
            self.emitir(f"{fin}:")
            return tmp
        if t == "Conversión" and hijos:
            tipo = hijos[0].valor if len(hijos) == 2 and hijos[0].tipo == "Tipo" else n.valor
            return self.conversion(tipo, self.expresion(hijos[-1]))
        if t == "ConversiónFuncional" and hijos and hijos[0].hijos:
            return self.conversion(n.valor, self.expresion(hijos[0].hijos[0]))
        if t == "Sizeof" and hijos:
            tam = TAMANOS.get(normalizar_tipo(hijos[0].valor)) if hijos[0].tipo == "Tipo" else None
            if tam is None:
                self.aviso(n, "sizeof de una expresión")
                return "?"
            return str(tam)
        self.aviso(n, f"expresión '{t}{(': ' + n.valor) if n.valor else ''}'")
        return "?"

    def conversion(self, tipo, x):
        tipo = normalizar_tipo(tipo)
        if not es_escalar(tipo) or tipo == "string":
            self.aviso(None, f"conversión a {tipo}")
            return "?"
        tmp = self.nuevo_temp()
        self.emitir(f"  {tmp} = ({tipo}) {x}")
        return tmp

    def logica(self, n, op):
        """&& y || con evaluación en corto circuito."""
        tmp, l_corto, l_fin = self.nuevo_temp(), self.nueva_etiqueta(), self.nueva_etiqueta()
        salto = "ifFalse" if op == "&&" else "if"
        self.emitir(f"  {salto} {self.expresion(n.hijos[0])} goto {l_corto}")
        self.emitir(f"  {salto} {self.expresion(n.hijos[1])} goto {l_corto}")
        self.emitir(f"  {tmp} = {'true' if op == '&&' else 'false'}")
        self.emitir(f"  goto {l_fin}")
        self.emitir(f"{l_corto}:")
        self.emitir(f"  {tmp} = {'false' if op == '&&' else 'true'}")
        self.emitir(f"{l_fin}:")
        return tmp

    def llamada(self, n):
        destino = n.hijos[0]
        if destino.tipo != "Identificador":
            self.aviso(n, f"llamada a método '{n.valor}' (las clases y objetos no se traducen)")
            return "?"
        nombre = destino.valor.replace("std::", "")
        args = list(n.hijos[1].hijos)
        firma = None
        for params in self.firmas.get(nombre, []):
            requeridos = sum(1 for _, d in params if d is None)
            if requeridos <= len(args) <= len(params):
                firma = params
                break
        if firma is not None:
            args += [d for _, d in firma[len(args):]]
        valores = []
        for k, a in enumerate(args):
            ref = firma is not None and firma[k][0].endswith("&")
            valores.append(self.direccion(a) if ref else self.expresion(a))
        for v in reversed(valores):
            self.emitir(f"  param {v}")
        etiqueta = self.nombres_funcion.get((nombre, len(args)), nombre) if firma is not None else nombre
        tmp = self.nuevo_temp()
        self.emitir(f"  {tmp} = call {etiqueta}, {len(args)}")
        return tmp


def generar(arbol):
    """API pública de la fase de código intermedio."""
    return GeneradorCodigoIntermedio().generar(arbol)
