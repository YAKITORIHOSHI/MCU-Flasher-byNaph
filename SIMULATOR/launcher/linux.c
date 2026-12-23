/* UBUNTU, LINUX_MINT and FEDORA: the program to double-click on Linux. It starts run.sh in its own folder.
 * run.sh and setup look at the real system, so the name on this file decides nothing. Built by build.sh. */
#define _POSIX_C_SOURCE 200809L
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char path[65536];
    const char name[] = "run.sh";
    ssize_t length = readlink("/proc/self/exe", path, sizeof path - sizeof name);
    if (length <= 0 || (size_t)length >= sizeof path - sizeof name) {
        fprintf(stderr, "MCU Simulator cannot find its folder.\n");
        return 1;
    }
    path[length] = '\0';
    strcpy(strrchr(path, '/') + 1, name);
    if (access(path, R_OK) != 0) {
        fprintf(stderr, "Keep this file inside MCU Flasher's SIMULATOR folder. Missing: %s\n", path);
        return 1;
    }
    char **command = calloc((size_t)argc + 2, sizeof *command);
    if (!command) return 1;
    char shell[] = "/bin/bash";
    command[0] = shell;
    command[1] = path;
    for (int index = 1; index < argc; ++index) command[index + 1] = argv[index];
    execv(shell, command);
    perror("MCU Simulator cannot start /bin/bash");
    return 1;
}
