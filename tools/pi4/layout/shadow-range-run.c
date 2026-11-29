#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#define APP "/opt/shadowdeploy/"
#define PERIOD_MS "100"
#define DEADLINE_MS "10"
#define STAGE_AT "20"

static volatile sig_atomic_t interrupted;

static void stop(int signo) {
    interrupted = signo;
}

static void die(const char *message) {
    perror(message);
    _exit(125);
}

static void close_unneeded(const int *fds, size_t count, int keep) {
    for (size_t i = 0; i < count; ++i) {
        if (fds[i] > STDERR_FILENO && fds[i] != keep) {
            close(fds[i]);
        }
    }
}

static int exited(pid_t pid) {
    int status;
    while (waitpid(pid, &status, 0) == -1) {
        if (errno != EINTR) {
            perror("waitpid");
            return 125;
        }
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}

static int await_ready(int fd) {
    struct pollfd ready = {.fd = fd, .events = POLLIN};
    int result = poll(&ready, 1, 8000);
    if (result == 0) {
        fputs("VL53L0X initialization timed out\n", stderr);
        return -1;
    }
    if (result == -1) {
        perror("poll VL53L0X readiness");
        return -1;
    }
    char marker;
    if (read(fd, &marker, 1) != 1 || marker != 'R') {
        fputs("VL53L0X initialization failed\n", stderr);
        return -1;
    }
    return 0;
}

static int transfer(FILE *events, int trigger, unsigned samples) {
    char *line = NULL;
    size_t capacity = 0;
    unsigned requested = 0;
    int status = 0;

    while (!interrupted && getline(&line, &capacity, events) >= 0) {
        const int is_meta = strncmp(line, "{\"type\":\"meta\",", 15) == 0;
        const int is_sample = strncmp(line, "{\"type\":\"sample\",", 17) == 0;
        if ((is_meta || is_sample) && requested < samples) {
            if (write(trigger, "g\n", 2) == -1) {
                perror("VL53L0X trigger");
                status = 1;
                break;
            }
            ++requested;
        }
        if (fputs(line, stdout) == EOF || fflush(stdout) == EOF) {
            perror("broker event output");
            status = 1;
            break;
        }
    }
    if (ferror(events) && !interrupted) {
        perror("read broker events");
        status = 1;
    }
    free(line);
    return status;
}

int main(int argc, char **argv) {
    if (argc > 1 && strcmp(argv[1], "--help") == 0) {
        puts("Usage: shadow-range-run [SAMPLES] [--phase-timing]\n"
             "Acquire VL53L0X data on /dev/i2c1 and stage the bundled candidate "
             "at sample 20. Default: 120 samples at 100 ms, 10 ms decision deadline.");
        return 0;
    }
    char *end = NULL;
    const char *count = argc > 1 ? argv[1] : "120";
    errno = 0;
    unsigned long samples = strtoul(count, &end, 10);
    if (errno || *count < '0' || *count > '9' || *end || samples < 21 ||
        samples > 4096 || argc > 3 || (argc == 3 && strcmp(argv[2], "--phase-timing") != 0)) {
        fputs("Usage: shadow-range-run [21-4096] [--phase-timing]\n", stderr);
        return 2;
    }

    struct sigaction action = {.sa_handler = stop};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) == -1 || sigaction(SIGINT, &action, NULL) == -1) {
        die("sigaction");
    }
    if (access("/dev/i2c1", R_OK | W_OK) == -1) {
        die("/dev/i2c1");
    }

    int fds[8];
    for (size_t i = 0; i < 8; i += 2) {
        if (pipe(&fds[i]) == -1) {
            die("pipe");
        }
    }
    const pid_t sensor = fork();
    if (sensor == -1) {
        die("fork VL53L0X");
    }
    if (sensor == 0) {
        if (dup2(fds[0], STDIN_FILENO) == -1 || dup2(fds[3], STDOUT_FILENO) == -1 ||
            dup2(fds[5], 3) == -1) {
            die("VL53L0X descriptors");
        }
        close_unneeded(fds, 8, 3);
        execl(APP "vl53l0x-reader", "vl53l0x-reader", "--wire", "--triggered",
              "--period-ms", PERIOD_MS, "--ready-fd", "3", (char *)NULL);
        die("exec VL53L0X reader");
    }
    close(fds[0]);
    close(fds[3]);
    close(fds[5]);
    if (await_ready(fds[4]) == -1) {
        kill(sensor, SIGTERM);
        exited(sensor);
        return 1;
    }
    close(fds[4]);

    const pid_t broker = fork();
    if (broker == -1) {
        perror("fork shadow-demo");
        kill(sensor, SIGTERM);
        exited(sensor);
        return 1;
    }
    if (broker == 0) {
        if (dup2(fds[2], 3) == -1 || dup2(fds[7], STDOUT_FILENO) == -1) {
            die("broker descriptors");
        }
        close_unneeded(fds, 8, 3);
        const char *const phase = argc == 3 ? "--phase-timing" : NULL;
        execl(APP "shadow-demo", APP "shadow-demo", "--worker", APP "shadow-worker",
              "--candidate-manifest", APP "candidate.manifest", "--stage-at", STAGE_AT,
              "--period-ms", PERIOD_MS, "--deadline-ms", DEADLINE_MS, "--samples", count,
              "--live-range-fd", "3", phase, (char *)NULL);
        die("exec shadow-demo");
    }
    close(fds[2]);
    close(fds[7]);
    signal(SIGPIPE, SIG_IGN);

    FILE *events = fdopen(fds[6], "r");
    int transfer_status = 1;
    if (events != NULL) {
        transfer_status = transfer(events, fds[1], (unsigned)samples);
        fclose(events);
    } else {
        perror("fdopen broker events");
        close(fds[6]);
    }
    close(fds[1]);
    if (transfer_status || interrupted) {
        kill(broker, SIGTERM);
        kill(sensor, SIGTERM);
    }
    const int broker_status = exited(broker);
    const int sensor_status = exited(sensor);
    if (interrupted) {
        return 128 + interrupted;
    }
    if (transfer_status != 0) {
        return transfer_status;
    }
    return broker_status != 0 ? broker_status : sensor_status;
}
