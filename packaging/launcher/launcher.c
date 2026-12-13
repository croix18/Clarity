/* Clarity.exe: starts the bundled Python with the Clarity app, passing any folder given on the
   command line (or dropped on the icon). Shows a plain message if the bundled files are missing. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

static void dir_of_exe(wchar_t *out, DWORD n) {
    GetModuleFileNameW(NULL, out, n);
    wchar_t *slash = wcsrchr(out, L'\\');
    if (slash) *slash = 0;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, PWSTR cmd, int show) {
    (void)h; (void)p; (void)show;
    wchar_t base[MAX_PATH], py[MAX_PATH + 64], bin[MAX_PATH + 16], app[MAX_PATH + 16];
    dir_of_exe(base, MAX_PATH);
    swprintf(py, MAX_PATH + 64, L"%ls\\runtime\\pythonw.exe", base);
    swprintf(bin, MAX_PATH + 16, L"%ls\\bin", base);
    swprintf(app, MAX_PATH + 16, L"%ls\\app", base);
    if (GetFileAttributesW(py) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Clarity's files are incomplete. Unzip the whole Clarity folder again and run "
                    L"Clarity.exe from inside it.", L"Clarity", MB_OK | MB_ICONERROR);
        return 1;
    }
    SetEnvironmentVariableW(L"CLARITY_BIN", bin);
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONHOME", NULL);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);

    size_t len = wcslen(py) + wcslen(cmd) + 32;
    wchar_t *line = (wchar_t *)HeapAlloc(GetProcessHeap(), 0, len * sizeof(wchar_t));
    swprintf(line, len, L"\"%ls\" -m clarity %ls", py, cmd);

    STARTUPINFOW si; PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof si); si.cb = sizeof si;
    ZeroMemory(&pi, sizeof pi);
    if (!CreateProcessW(py, line, NULL, NULL, FALSE, 0, NULL, app, &si, &pi)) {
        MessageBoxW(NULL, L"Clarity couldn't start its bundled Python.", L"Clarity", MB_OK | MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
