// Capture the return PC, post-call SP, fixed and callee-saved registers
// before the C prologue can reuse them. Caller-saved registers start zero.
#ifdef CAPTURE_GL
#define PRESENT SDL_GL_SwapWindow
#else
#define PRESENT SDL_RenderPresent
#endif
.text
.globl PRESENT
.type PRESENT, @function
.hidden registers, present
PRESENT:
#ifdef __x86_64__
    mov (%rsp), %rax
    mov %rax, registers+8(%rip)
    lea 8(%rsp), %rax
    mov %rax, registers+16(%rip)
    mov %rbx, registers+24(%rip)
    mov %rbp, registers+40(%rip)
    .irp i,12,13,14,15
        mov %r\i, registers+8*\i(%rip)
    .endr
    mov %fs:0, %rax
    mov %rax, registers+128(%rip)
    jmp present
#else
    lla t0, registers
    .irp i,1,2,3,4,8,9,18,19,20,21,22,23,24,25,26,27
        sd x\i, 8*\i(t0)
    .endr
    .irp i,8,9,18,19,20,21,22,23,24,25,26,27
        fsd f\i, 8*(32+\i)(t0)
    .endr
    tail present
#endif
.size PRESENT, .-PRESENT

#ifdef CAPTURE_THREADS
// Each arriving thread owns this save area on its own stack. The C hook
// copies it before entering glibc, while the caller's frames stay live.
.globl pthread_barrier_wait
.type pthread_barrier_wait, @function
.hidden arrive
pthread_barrier_wait:
    xor %esi, %esi  // null mutex denotes a barrier
.size pthread_barrier_wait, .-pthread_barrier_wait
.globl pthread_cond_wait
.type pthread_cond_wait, @function
pthread_cond_wait:
    sub $136, %rsp
    mov 136(%rsp), %rax
    mov %rax, 8(%rsp)
    lea 144(%rsp), %rax
    mov %rax, 16(%rsp)
    mov %rbx, 24(%rsp)
    mov %rbp, 40(%rsp)
    .irp i,12,13,14,15
        mov %r\i, 8*\i(%rsp)
    .endr
    mov %fs:0, %rax
    mov %rax, 128(%rsp)
    mov %rsp, %rdx
    call arrive
    add $136, %rsp
    ret
.size pthread_cond_wait, .-pthread_cond_wait
#endif
.section .note.GNU-stack,"",@progbits
