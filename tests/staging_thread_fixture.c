// Linux host test: fail the first pthread_create after the running broker is armed.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int pthread_create(pthread_t* id, const pthread_attr_t* attr, void* (*entry)(void*), void* arg) {
    const char* marker = getenv("SHADOW_TEST_FAIL_THREAD_ONCE");
    if (marker && unlink(marker) == 0) return EAGAIN;
    void* symbol = dlsym(RTLD_NEXT, "pthread_create");
    int (*original)(pthread_t*, const pthread_attr_t*, void* (*)(void*), void*);
    if (!symbol) return EAGAIN;
    memcpy(&original, &symbol, sizeof(original));
    return original(id, attr, entry, arg);
}
