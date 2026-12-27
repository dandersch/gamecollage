// The recorder sends either one input or a pipe over a private seqpacket
// socket. A pipe requests a copy-on-write image of the current frame. Only
// the parent has the worker threads: the child must never run game code,
// atfork handlers or libc cleanup. The last lease closing releases it.
#include <errno.h>
#include <signal.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <unistd.h>

static int recording_input(void *io, size_t width) {
    for (;;) {
        struct iovec vec = {io, width};
        _Alignas(struct cmsghdr) char buffer[CMSG_SPACE(sizeof(int))];
        struct msghdr msg = {.msg_iov = &vec, .msg_iovlen = 1,
                             .msg_control = buffer, .msg_controllen = sizeof buffer};
        ssize_t n = recvmsg(STDIN_FILENO, &msg, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n == 0) return 0;
        if (n == (ssize_t)width && !msg.msg_controllen && !msg.msg_flags) return 1;
        struct cmsghdr *h = CMSG_FIRSTHDR(&msg);
        if (n != 1 || msg.msg_flags || !h || h->cmsg_level != SOL_SOCKET ||
            h->cmsg_type != SCM_RIGHTS || h->cmsg_len != CMSG_LEN(sizeof(int))) _exit(1);
        int pipe;
        memcpy(&pipe, CMSG_DATA(h), sizeof pipe);
        signal(SIGCHLD, SIG_IGN);
        pid_t pid = syscall(SYS_fork);
        if (pid == 0) {
            if (dup2(pipe, 0) < 0 || syscall(SYS_close_range, 1, ~0U, 0)) _exit(1);
            char byte;
            while (read(0, &byte, 1) < 0 && errno == EINTR) {}
            _exit(0);
        }
        close(pipe);
        if (write(STDIN_FILENO, &pid, sizeof pid) != sizeof pid) _exit(1);
    }
}
