/* GMScreen.exe - starts GM's Screen with the Python runtime installed next to it.

   Runs  <exe folder>\app\gm_screen.py  with  <exe folder>\python313.dll  (Py_Main), so the process, taskbar
   entry and Task Manager show "GM's Screen" instead of python.exe. python313._pth next to the DLL sets
   sys.path (Lib, DLLs, Lib\site-packages, app) and isolates it from any other Python on the PC.

   Build (MinGW-w64):
     x86_64-w64-mingw32-windres launcher.rc -O coff -o launcher.res
     x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows launcher.c launcher.res -o GMScreen.exe
*/
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define PY_DLL L"python313.dll"
#define EXIT_REPORTED 3          /* gm_screen.py already showed the error */
#define TITLE L"GM's Screen"
#define PATHLEN 32768

typedef int (*py_main_fn)(int, wchar_t **);

static void error_box(const wchar_t *text)
{
    MessageBoxW(NULL, text, TITLE, MB_OK | MB_ICONERROR);
}

static int exists(const wchar_t *dir, const wchar_t *rel, wchar_t *out)
{
    _snwprintf(out, PATHLEN, L"%ls\\%ls", dir, rel);
    out[PATHLEN - 1] = 0;
    return GetFileAttributesW(out) != INVALID_FILE_ATTRIBUTES;
}

int wmain(int argc, wchar_t **argv)
{
    static wchar_t dir[PATHLEN], dll[PATHLEN], script[PATHLEN], check[PATHLEN], msg[PATHLEN];
    static const wchar_t *required[] = { PY_DLL, L"python313._pth", L"Lib\\encodings\\__init__.py",
                                         L"app\\gm_screen.py", NULL };
    DWORD n = GetModuleFileNameW(NULL, dir, PATHLEN);
    if (n == 0 || n >= PATHLEN) {
        error_box(L"Could not find where GM's Screen is installed.");
        return 1;
    }
    wchar_t *slash = wcsrchr(dir, L'\\');
    if (slash) *slash = 0;

    for (int i = 0; required[i]; i++) {
        if (!exists(dir, required[i], check)) {
            _snwprintf(msg, PATHLEN, L"GM's Screen is not installed correctly: this file is missing:\n\n%ls\n\n"
                       L"Run the GM's Screen installer again to repair it.", check);
            error_box(msg);
            return 1;
        }
    }
    exists(dir, PY_DLL, dll);
    exists(dir, L"app\\gm_screen.py", script);

    /* Search the install folder for the DLL's own dependencies (vcruntime140.dll, python3.dll). */
    HMODULE py = LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!py) {
        _snwprintf(msg, PATHLEN, L"Could not load %ls (error %lu).\n\nRun the GM's Screen installer again to repair it.",
                   dll, GetLastError());
        error_box(msg);
        return 1;
    }
    py_main_fn py_main = (py_main_fn)(void *)GetProcAddress(py, "Py_Main");
    if (!py_main) {
        error_box(L"The bundled Python runtime is damaged (no Py_Main). Run the GM's Screen installer again.");
        return 1;
    }

    /* python argv: <this exe> <app\gm_screen.py> <our arguments...> */
    wchar_t **pyargv = (wchar_t **)calloc((size_t)argc + 2, sizeof(wchar_t *));
    if (!pyargv) return 1;
    pyargv[0] = argv[0];
    pyargv[1] = script;
    for (int i = 1; i < argc; i++) pyargv[i + 1] = argv[i];
    int rc = py_main(argc + 1, pyargv);

    if (rc != 0 && rc != EXIT_REPORTED) {
        wchar_t logs[PATHLEN];
        DWORD m = GetEnvironmentVariableW(L"LOCALAPPDATA", logs, PATHLEN);
        if (m == 0 || m >= PATHLEN) wcscpy(logs, L"%LOCALAPPDATA%");
        _snwprintf(msg, PATHLEN, L"GM's Screen stopped with an error (exit code %d).\n\nDetails are in:\n"
                   L"%ls\\GMScreen\\logs\\gmscreen.log", rc, logs);
        error_box(msg);
    }
    return rc;
}
