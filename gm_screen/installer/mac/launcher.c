/* GMScreen (macOS) - Contents/MacOS/GMScreen inside GMScreen.app.

   Loads the bundled Python (Contents/Resources/python/lib/libpython3.13.dylib) and runs
   Contents/Resources/app/gm_screen.py in this process, so the Dock, menu bar and Activity Monitor show
   "GM's Screen" with its icon instead of "Python". The runtime is isolated from any other Python on the Mac
   (no PYTHON* variables, no user site-packages), and nothing it sets leaks into Blender, Painter or Unreal
   when GM's Screen starts them.

   Build (on Linux or macOS, with zig from `pip install ziglang`):
     python -m ziglang cc -target aarch64-macos.14.0 -O2 -I <python include dir> launcher.c -o GMScreen
   build_mac.py does this. Needs only the Python headers (no macOS SDK): the symbols are looked up at run time.
*/
#include <Python.h>
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define EXIT_REPORTED 3     /* gm_screen.py already showed the error */
#define PY_LIB "Resources/python/lib/libpython3.13.dylib"
#define PY_HOME "Resources/python"
#define SCRIPT "Resources/app/gm_screen.py"

extern char **environ;

/* Shows a dialog with osascript (no Cocoa needed). Text must not contain double quotes. */
static void alert(const char *text)
{
    char script[8192];
    snprintf(script, sizeof script,
             "display alert \"GM's Screen\" message \"%s\" as critical buttons {\"OK\"} default button \"OK\"", text);
    for (char *p = script + 30; *p; p++)   /* keep the AppleScript string intact */
        if (*p == '\\') *p = '/';
    char *argv[] = { "/usr/bin/osascript", "-e", script, NULL };
    pid_t pid;
    if (posix_spawn(&pid, argv[0], NULL, NULL, argv, environ) == 0) {
        int st;
        waitpid(pid, &st, 0);
    }
    fprintf(stderr, "GM's Screen: %s\n", text);
}

static int exists(const char *path)
{
    struct stat st;
    return stat(path, &st) == 0;
}

#define SYM(name) typeof(&name) p_##name = (typeof(&name))dlsym(lib, #name); \
    if (!p_##name) { alert("The bundled Python runtime is damaged (missing " #name "). Download GM's Screen again."); return 1; }

int main(int argc, char **argv)
{
    char exe[PATH_MAX], real[PATH_MAX], contents[PATH_MAX], lib_path[PATH_MAX], home[PATH_MAX], script[PATH_MAX],
         msg[PATH_MAX + 512];
    uint32_t size = sizeof exe;
    if (_NSGetExecutablePath(exe, &size) != 0 || !realpath(exe, real)) {
        alert("Could not find where GM's Screen is installed.");
        return 1;
    }
    /* real = .../GMScreen.app/Contents/MacOS/GMScreen -> contents = .../GMScreen.app/Contents */
    strcpy(contents, real);
    for (int i = 0; i < 2; i++) {
        char *slash = strrchr(contents, '/');
        if (!slash) { alert("GM's Screen is not inside its app bundle."); return 1; }
        *slash = 0;
    }
    snprintf(lib_path, sizeof lib_path, "%s/%s", contents, PY_LIB);
    snprintf(home, sizeof home, "%s/%s", contents, PY_HOME);
    snprintf(script, sizeof script, "%s/%s", contents, SCRIPT);
    const char *required[] = { lib_path, script, NULL };
    for (int i = 0; required[i]; i++) {
        if (!exists(required[i])) {
            snprintf(msg, sizeof msg, "GM's Screen is not installed correctly: this file is missing:\n\n%s\n\n"
                     "Download GM's Screen again and replace the app in Applications.", required[i]);
            alert(msg);
            return 1;
        }
    }

    void *lib = dlopen(lib_path, RTLD_NOW | RTLD_GLOBAL);
    if (!lib) {
        snprintf(msg, sizeof msg, "Could not load the bundled Python:\n\n%s", dlerror());
        alert(msg);
        return 1;
    }
    SYM(PyConfig_InitPythonConfig)
    SYM(PyConfig_SetBytesString)
    SYM(PyConfig_SetBytesArgv)
    SYM(PyConfig_Clear)
    SYM(Py_InitializeFromConfig)
    SYM(PyStatus_Exception)
    SYM(Py_ExitStatusException)
    SYM(Py_RunMain)

    /* sys.argv = [gm_screen.py, our arguments...]; drop the -psn_ argument old macOS versions pass. */
    char **pargv = calloc((size_t)argc + 1, sizeof *pargv);
    int pargc = 0;
    pargv[pargc++] = script;
    for (int i = 1; i < argc; i++)
        if (strncmp(argv[i], "-psn_", 5) != 0)
            pargv[pargc++] = argv[i];

    /* Tells gm_screen.py it runs as the app (log to file when there is no terminal). It removes the variable
       again at start, so programs it launches do not see it. */
    setenv("GMS_LAUNCHER", "mac", 1);

    PyConfig config;
    p_PyConfig_InitPythonConfig(&config);
    /* Isolated from other Pythons, but not "isolated mode" (that would also keep the app folder off sys.path). */
    config.use_environment = 0;             /* ignore PYTHONPATH, PYTHONHOME, ... */
    config.user_site_directory = 0;         /* no ~/Library/Python/3.13 site-packages */
    config.parse_argv = 0;                  /* sys.argv is exactly pargv; no python options parsed */
    config.safe_path = 0;                   /* the app folder (gm_screen.py's) goes on sys.path */
    config.write_bytecode = 0;              /* the bundle is read-only; .pyc files ship precompiled */
    config.pathconfig_warnings = 0;
    PyStatus st = p_PyConfig_SetBytesString(&config, &config.home, home);
    if (!p_PyStatus_Exception(st)) st = p_PyConfig_SetBytesString(&config, &config.program_name, real);
    if (!p_PyStatus_Exception(st)) st = p_PyConfig_SetBytesString(&config, &config.executable, real);
    if (!p_PyStatus_Exception(st)) st = p_PyConfig_SetBytesString(&config, &config.run_filename, script);
    if (!p_PyStatus_Exception(st)) st = p_PyConfig_SetBytesArgv(&config, pargc, pargv);
    if (!p_PyStatus_Exception(st)) st = p_Py_InitializeFromConfig(&config);
    p_PyConfig_Clear(&config);
    if (p_PyStatus_Exception(st)) {
        alert("The bundled Python could not start. Download GM's Screen again and replace the app in Applications.");
        p_Py_ExitStatusException(st);
    }
    int code = p_Py_RunMain();
    if (code != 0 && code != EXIT_REPORTED) {
        snprintf(msg, sizeof msg, "GM's Screen stopped unexpectedly (exit code %d).\n\n"
                 "Details: ~/Library/Logs/GMScreen/gmscreen.log", code);
        alert(msg);
    }
    return code;
}
