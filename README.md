# Compilador de C++ en Python — de código fuente a ensamblador ejecutable

El proyecto implementa las cinco fases de un compilador para un subconjunto de C++: análisis léxico, sintáctico y semántico, generación de código intermedio de tres direcciones y traducción a ensamblador. El ensamblador generado se ejecuta en un emulador escrito en Python, así que se puede ver la salida real del programa sin instalar nada más. La interfaz anima cada fase paso a paso.

Para ejecutarlo se necesita Python 3.10 o posterior con Tkinter (en Windows y macOS ya viene incluido; en Linux se instala con `sudo apt install python3-tk` o `sudo dnf install python3-tkinter`). No hace falta ninguna otra biblioteca. Desde la carpeta del proyecto:

```
python interfaz.py
```

También se puede probar sin interfaz: `python sintactico.py ejemplos/correcto.cpp` imprime el árbol y los errores sintácticos, `python semantico.py ejemplos/calculadora.cpp` imprime la tabla de símbolos y los errores semánticos, y `python emulador.py programa.asm` ejecuta un archivo de ensamblador (por ejemplo, uno copiado de la pestaña Ensamblador).

## Archivos

`interfaz.py` es la ventana completa. Tiene un editor con números de línea e indicadores L·S·M, tarjetas de las cinco fases, el panel del proceso y pestañas para el árbol, los tokens, los símbolos, los errores, el código intermedio, el ensamblador, la consola y la bitácora. La animación avanza paso a paso con retraso ajustable y se puede exportar un informe en .txt.

| Archivo | Fase | Qué hace |
|---|---|---|
| `analizador_lexico.py` | 1. Léxico | El analizador léxico del equipo, sin modificaciones. También se puede abrir solo, con su propia ventana. |
| `lexico.py` | 1. Léxico | Puente: ejecuta ese léxico, descarta los comentarios, traduce sus categorías (Palabra reservada, Identificador, Entero…) a los tipos que usa el sintáctico y agrega la posición de cada token. |
| `sintactico.py` | 2. Sintáctico | Analizador de descenso recursivo con recuperación de errores en modo pánico. Construye el árbol sintáctico. |
| `semantico.py` | 3. Semántico | Recorre el árbol, construye la tabla de símbolos por ámbitos y revisa los tipos. |
| `codigo_intermedio.py` | 4. Código intermedio | Convierte el árbol en código de tres direcciones (temporales `t1`, etiquetas `L1`, saltos condicionales). |
| `ensamblador.py` | 5. Ensamblador | Traduce el código de tres direcciones a ensamblador estilo x86 con marcos de pila. |
| `emulador.py` | 5. Ejecución | Ensambla el texto generado y lo ejecuta instrucción por instrucción. Incluye la biblioteca de rutinas (`sqrt`, `pow`, `max`…). |

La carpeta `ejemplos/` trae seis programas de prueba: uno correcto que usa clases y `vector`, uno con errores léxicos, uno con errores sintácticos, dos con errores semánticos y `ejecutable.cpp`, que recorre las cinco fases y se ejecuta en el emulador. Se abren desde el botón Ejemplos.

Atajos: F5 compila, F6 pausa o continúa, F10 avanza un paso, Esc detiene.

## Cómo se unen las fases

Cada fase se ejecuta solo si la anterior terminó sin errores, y la interfaz carga cada módulo por su nombre. Si alguien del equipo actualiza un archivo, basta con reemplazarlo mientras conserve la función que la interfaz llama:

```python
lexico.analizar(codigo)                   # -> (tokens, errores)
sintactico.analizar(tokens)               # -> ResultadoSintactico(arbol, errores, pasos, nodos)
semantico.analizar(arbol, tokens)         # -> {"simbolos", "errores", "pasos"}
codigo_intermedio.generar(arbol)          # -> {"codigo", "texto", "temporales", "avisos"}
ensamblador.traducir(intermedio)          # -> {"codigo", "texto", "bloques", "avisos", "ejecutable", ...}
emulador.ejecutar(texto_asm, entrada="")  # -> {"salida", "codigo_salida", "pasos", "traza", "error", ...}
```

**Léxico.** Si el compañero actualiza su archivo, basta con reemplazar `analizador_lexico.py` por la versión nueva, siempre que conserve la clase `AnalizadorLexicoCPP` y los nombres de sus categorías de token. Si agrega una categoría nueva, hay que añadirla al diccionario `MAPA_TIPOS` de `lexico.py`.

**Semántico.** La interfaz lo ejecuta cuando no hay errores sintácticos. Devuelve:

```python
{
    "simbolos": [  # se muestran en la pestaña Símbolos
        {"nombre": "sumar", "categoria": "función", "tipo": "int (int, int)",
         "ambito": "global", "linea": 5},
    ],
    "errores": [   # mismo formato que los demás errores
        {"fase": "Semántico", "mensaje": "'sumar' espera 2 argumentos y recibe 1",
         "linea": 14, "columna": 18, "sugerencia": "Agrega los argumentos que faltan.",
         "esperado": "(int, int)", "encontrado": "(int)", "regla": "Llamada a función"},
    ],
    "pasos": [     # la interfaz los anima uno por uno
        {"regla": "Llamada a función", "linea": 14, "columna": 18, "largo": 8,
         "esperado": "(int, int)", "encontrado": "(int)",
         "pila": ["global", "main"], "error": True, "mensaje": "..."},
        {"regla": "Declaración de variable", "linea": 11, "columna": 9, "largo": 5,
         "esperado": "'total' nuevo en «main»", "encontrado": "variable: int",
         "pila": ["global", "main"], "error": False, "mensaje": "...", "simbolo": 5},
    ],
}
```

Cada paso con `"error": True` corresponde, en el mismo orden, a un elemento de `errores`. Un paso con la clave `simbolo` indica en qué momento se registró ese símbolo, y la interfaz lo agrega a la pestaña Símbolos en ese instante, así que la tabla se va llenando durante la animación.

El `arbol` que recibe es un `Nodo` de `sintactico.py` con `tipo`, `valor`, `hijos`, `linea` y `columna`. Los nodos más útiles son `Función` (hijos: `Tipo`, `Parámetros`, `Bloque`), `Prototipo`, `Clase` y `Estructura` (con `Acceso`, `Campo`, `Método`, `Constructor`, `Destructor`), `DeclaraciónVariable` y `DeclaraciónGlobal` (hijos: `Tipo` y uno o más `Variable`; el valor de `Variable` incluye `*` o `&` si es puntero o referencia), `Asignación`, `Binaria` (el valor es el operador), `Llamada` (hijos: la expresión llamada y `Argumentos`), `Identificador` (con nombres calificados como `std::cout`) y los literales (`LiteralEntero`, `LiteralFlotante`, `LiteralCadena`, etc.). Para ver la estructura exacta de cualquier programa se puede usar `print(arbol.como_texto())`.

**Código intermedio y ensamblador.** Corren cuando no hay errores semánticos. El código intermedio aparece en la pestaña Intermedio; después cada instrucción se traduce a su bloque de ensamblador, que se resalta en la pestaña Ensamblador. Si el programa se puede ejecutar, el emulador lo corre, la animación recorre las primeras 400 instrucciones mostrando los registros, y la salida queda en la pestaña Consola. Los datos para `cin` se escriben en el campo Entrada de esa pestaña; si faltan, se piden con un cuadro de diálogo.

## Qué reconoce el sintáctico

En el nivel superior reconoce directivas del preprocesador (`#include <...>` o `"..."`, `#define` y las demás se leen hasta el fin de línea), `using namespace`, `namespace`, `typedef`, `enum` y `enum class`, plantillas sencillas (`template <typename T>`), clases, structs y uniones con herencia y especificadores de acceso, funciones, prototipos y variables globales. Dentro de las clases acepta campos, métodos (con `const`, `override`, `= 0`, `= default`), constructores con lista de inicialización, destructores, sobrecarga de operadores, y métodos y constructores definidos fuera de la clase (`Clase::metodo`). Los tipos pueden ser compuestos (`unsigned long long`), calificados (`std::string`), plantillas anidadas (`map<string, vector<int>>`), punteros, referencias y arreglos.

En las sentencias acepta declaraciones locales con inicialización por `=`, por `( )` o por `{ }`, `if/else`, `while`, `do-while`, `for` clásico y por rango (`for (int x : v)`), `switch/case/default`, `return`, `break`, `continue`, `try/catch` y `throw`. Las expresiones siguen la precedencia de C++: asignaciones compuestas, ternario, operadores lógicos y de bits, comparaciones, `<<` y `>>` (como en `cout << x`), aritméticos, unarios (`*p`, `&x`, `!`, `~`, `++`, `--`), `sizeof`, `new`/`delete`/`delete[]`, conversiones `(int) x` y `static_cast<T>(x)`, acceso con `.` y `->`, llamadas e índices. No soporta lambdas ni macros con parámetros.

Cuando encuentra un error, lo reporta donde un compilador lo marcaría (un `;` faltante se señala al final de la línea anterior) y se sincroniza para seguir buscando errores sin generar cascadas. Olvidar el `;` después de la `}` de una clase se reporta sin detener el análisis del resto del archivo.

## Qué revisa el semántico

Recorre el árbol en el mismo orden en que está escrito el programa, como un compilador de una sola pasada. Cada declaración se guarda en la tabla de símbolos del ámbito donde aparece (global, espacio de nombres, clase, función o bloque, por ejemplo `main › for`) y cada nombre que se usa se busca desde el ámbito más interno hacia afuera; al cerrar un bloque sus variables locales dejan de ser visibles. Al mismo tiempo calcula el tipo de cada expresión. Las clases se revisan en dos pasadas: primero se registran todos sus miembros y después se analizan los cuerpos de los métodos, porque en C++ un método puede usar atributos que están declarados más abajo.

Las verificaciones se agrupan así:

- **Nombres:** variables, funciones y tipos que se usan sin declararse (con sugerencia cuando hay un nombre parecido, por ejemplo `edda` → `edad`, o cuando la variable existe pero en otra función), redeclaraciones en el mismo ámbito, usar `cout`, `string` o `vector` sin `std` o sin su `#include`.
- **Tipos:** inicializaciones y asignaciones incompatibles (`string s = 5;`, `int n = "25";`, `char c = "a";`), operadores con tipos que no aceptan (`%` con `double`, `string + int`, sumar dos textos entre comillas, comparar `string` con `int`), condiciones que no se pueden evaluar como verdadero o falso, conversiones imposibles (`(int) texto`), pérdida de decimales dentro de llaves (`int k{3.7};`), punteros mezclados con valores, `cin >>` y `cout <<` al revés o sin variable.
- **Funciones:** número y tipo de argumentos, tomando en cuenta sobrecarga y valores por defecto; referencias que reciben un valor en lugar de una variable; `return` con el tipo incorrecto o con valor en una función `void`; funciones que deben devolver algo y no tienen `return`; funciones redefinidas o con prototipo distinto; `main` que no devuelve `int`; funciones conocidas de la biblioteca (`sqrt`, `pow`, `stoi`, `to_string`, `getline`, `max`…).
- **Variables y arreglos:** modificar una constante, constantes y referencias sin valor inicial, asignar a algo que no es variable (`5 = n;`), `auto` sin valor, variables `void`, tamaño de arreglo no entero o menor que uno, demasiados valores en la lista, índice constante fuera del arreglo, copiar un arreglo completo con `=`, texto más largo que un arreglo `char`.
- **Clases:** atributos o métodos que no existen, acceso a miembros `private` o `protected` desde fuera, `.` usado con punteros y `->` con objetos, constructores que no existen o que no reciben esos argumentos, objetos de clases abstractas, métodos `const` que modifican atributos, métodos definidos fuera de la clase que no coinciden con su prototipo, `override` sin método virtual en la base, atributos `const` que el constructor no inicializa.
- **Control:** `break` y `continue` fuera de un ciclo, `switch` con `double` o `string`, `case` repetidos, con decimales o con variables, recorrer con `for` de rango algo que no es un arreglo o contenedor, división entre cero constante.

Cuando el tipo de algo no se puede determinar (por ejemplo, lo que devuelve una función poco común de la biblioteca, o una expresión que ya tuvo un error) se marca como desconocido y se acepta en cualquier lugar. Así un error no provoca otros en cascada y no se marcan como incorrectos programas válidos. Cada error trae una sugerencia de cómo corregirlo, que aparece abajo de las pestañas al seleccionarlo.

`ejemplos/calculadora.cpp` tiene tres errores semánticos sencillos y `ejemplos/errores_semanticos.cpp` tiene uno distinto en casi cada línea de `main`, útil para la presentación.

## Código intermedio

`codigo_intermedio.py` genera código de tres direcciones: cada instrucción tiene a lo más un operador y guarda los resultados parciales en temporales `t1, t2…`. Estas son todas las formas que produce, y `ensamblador.py` lee exactamente estas:

```
func nombre : tipo       param x : tipo        var x : tipo        array a[5] : tipo
x = a                    x = a op b            x = op a            x = (tipo) a
x = a[i]                 a[i] = x              x = &a              x = *p           *p = x
L1:                      goto L1               ifFalse a goto L1   if a goto L1
param a                  x = call f, n         return a            print a          read x
end func nombre
```

Por ejemplo, `int sumar(int a, int b) { int r = a + b; return r; }` queda así:

```
func sumar : int
  param a : int
  param b : int
  var r : int
  t1 = a + b
  r = t1
  return r
end func sumar
```

Los `&&` y `||` se evalúan en corto circuito con saltos, `x++` guarda el valor anterior en un temporal, `cout << a << b` se vuelve `print a` / `print b`, `cin >> x` se vuelve `read x` y `endl` se vuelve `"\n"`. Las constantes de `#define N 5` y de `enum` se sustituyen por su valor. El `for` por rango sobre un arreglo se convierte en un ciclo con índice. Los argumentos de un parámetro por referencia (`int&`) se pasan con su dirección (`t = &x`), y cuando una variable de un bloque interno oculta a otra con el mismo nombre se renombra (`x_2`).

Lo que no se puede traducir (clases, structs, `vector`, métodos, `new`/`delete`, arreglos de varias dimensiones) se marca con `# no soportado: …` y se lista en `avisos`.

## Ensamblador y ejecución

`ensamblador.py` hace la traducción clásica de un compilador sencillo, sin asignación de registros: cada instrucción de tres direcciones carga sus operandos en `AX` y `BX`, opera y guarda el resultado en memoria. Encima de cada bloque queda como comentario la instrucción intermedia de la que salió:

```asm
; ───── func sumar : int ─────
;   [BP+2]   a : int  (parámetro)
;   [BP+3]   b : int  (parámetro)
;   [BP-1]   r : int  (variable)
;   [BP-2]   t1 : temporal
sumar PROC
    PUSH BP                   ; prólogo: guarda el marco anterior
    MOV BP, SP
    SUB SP, 2                 ; 2 celdas para variables y temporales
    ; var r : int
    ; t1 = a + b
    MOV AX, [BP+2]            ; a
    MOV BX, [BP+3]            ; b
    ADD AX, BX
    MOV [BP-2], AX            ; t1
    ...
fin_sumar:
    MOV SP, BP                ; epílogo
    POP BP
    RET
sumar ENDP
```

Así se organiza la memoria del programa traducido:

- **Marco de pila.** Cada función empieza con `PUSH BP / MOV BP, SP / SUB SP, n`. Los parámetros quedan en `[BP+2]`, `[BP+3]`…, y las variables, arreglos y temporales en `[BP-1]`, `[BP-2]`…. El comentario al inicio de cada función muestra dónde quedó cada nombre.
- **Llamadas.** Los argumentos se apilan de derecha a izquierda con `PUSH`, `CALL` guarda la dirección de regreso, quien llama limpia la pila con `ADD SP, n` y el resultado regresa en `AX`. Por eso la recursión funciona: cada llamada tiene su propio marco.
- **Datos globales.** Las variables globales y las cadenas van en `.data`. La etiqueta `_start` inicializa las globales, llama a `main` y termina con `HLT`; el valor que devuelve `main` es el código de salida.
- **Tipos.** Los enteros usan `ADD`, `SUB`, `IMUL` e `IDIV` (que deja el cociente en `AX` y el residuo en `DX`, como en x86). Los reales usan `FADD`, `FSUB`, `FMUL` y `FDIV`. Al guardar en una variable se convierte con `CVTSI2SD` (entero a real) o `CVTTSD2SI` (real a entero, truncando), así que `int q = 2.9;` guarda 2 y `double d = 10; d / 4` da 2.5.
- **Arreglos, punteros y referencias.** `LEA SI, [BP-7]` obtiene la dirección de un arreglo y `[SI]` accede al elemento. Un parámetro `int a[]` o `int*` guarda esa dirección. Un parámetro `int&` también guarda una dirección, y cada uso pasa por ella.

`emulador.py` es la máquina destino: un x86 simplificado. Tiene los registros `AX, BX, CX, DX, SI, DI, BP, SP` y 65 536 celdas de memoria, con `.data` al inicio y la pila al final. Cada celda guarda un valor completo (entero, real o cadena), así que un arreglo de 5 enteros ocupa 5 celdas y `p + 1` apunta al siguiente elemento.

| Grupo | Instrucciones |
|---|---|
| Movimiento | `MOV`, `LEA`, `PUSH`, `POP` |
| Enteros | `ADD`, `SUB`, `IMUL`, `IDIV`, `NEG`, `AND`, `OR`, `XOR`, `NOT`, `SHL`, `SAR` |
| Reales | `FADD`, `FSUB`, `FMUL`, `FDIV`, `CVTSI2SD`, `CVTTSD2SI` |
| Comparación | `CMP`, `SETE`, `SETNE`, `SETL`, `SETLE`, `SETG`, `SETGE` |
| Saltos | `JMP`, `JE`/`JZ`, `JNE`/`JNZ`, `JL`, `JLE`, `JG`, `JGE`, `CALL`, `RET`, `HLT` |
| Sistema | `OUT op` (`cout`, con `OUT AX, char` para caracteres), `IN op, tipo` (`cin`) |

Cuando `CALL` apunta a una rutina que no está en el programa, el emulador la busca en su biblioteca: `sqrt`, `pow`, `abs`, `fabs`, `floor`, `ceil`, `round`, `trunc`, `sin`, `cos`, `tan`, `exp`, `log`, `log10`, `max`, `min`, `rand`, `srand`, `time`, `to_string`, `stoi`, `stod`, `toupper`, `tolower`, `isdigit`, `isalpha`. Como cualquier rutina, toma los argumentos de la pila y deja el resultado en `AX`.

Detecta como errores de ejecución la división entera entre cero, el desbordamiento de pila (recursión infinita) y los ciclos que pasan de un millón de instrucciones. Los reales se imprimen como lo hace `cout` (6 cifras significativas), y `-7 / 2` y `-7 % 3` truncan hacia cero como en C++.

Se puede ejecutar todo lo que no usa clases: funciones (con recursión, sobrecarga por número de argumentos y valores por defecto), variables `int`/`double`/`char`/`bool`/`string`, arreglos de una dimensión, punteros, referencias, `if`, `while`, `do-while`, `for`, `for` por rango, `switch`, `break`/`continue`, `cin`/`cout` y variables globales. Los enteros no se desbordan a 32 bits. Si el programa usa algo fuera de esto, el ensamblador se genera de todos modos con `NOP ; [no soportado]` en esas partes y la consola explica por qué no se ejecuta.
