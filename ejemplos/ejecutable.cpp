// Programa de ejemplo para la fase 5: se traduce a ensamblador y se ejecuta en el emulador.
// Escribe la entrada en la pestaña Consola (por ejemplo: 6) o el programa la pedirá al ejecutar.
#include <iostream>
#include <cmath>
#define N 5
using namespace std;

int llamadas = 0;

int factorial(int n) {
    llamadas++;
    if (n <= 1)
        return 1;
    return n * factorial(n - 1);
}

double promedio(int datos[], int n) {
    double suma = 0;
    for (int i = 0; i < n; i++)
        suma += datos[i];
    return suma / n;
}

void intercambiar(int& a, int& b) {
    int aux = a;
    a = b;
    b = aux;
}

void ordenar(int v[], int n) {
    for (int i = 0; i < n - 1; i++)
        for (int j = 0; j < n - 1 - i; j++)
            if (v[j] > v[j + 1])
                intercambiar(v[j], v[j + 1]);
}

int main() {
    int numeros[N] = {23, 4, 16, 8, 15};
    int x;
    cout << "Escribe un numero: ";
    cin >> x;

    cout << x << "! = " << factorial(x) << " (" << llamadas << " llamadas)" << endl;
    cout << "raiz de " << x << " = " << sqrt(x) << endl;

    ordenar(numeros, N);
    cout << "ordenados:";
    for (int n : numeros)
        cout << " " << n;
    cout << endl;
    cout << "promedio = " << promedio(numeros, N) << endl;

    int pares = 0;
    for (int i = 1; i <= x; i++) {
        if (i % 2 != 0)
            continue;
        pares++;
    }
    switch (pares) {
        case 0:  cout << "sin pares" << endl; break;
        case 1:  cout << "un par" << endl; break;
        default: cout << pares << " pares hasta " << x << endl;
    }
    return 0;
}
