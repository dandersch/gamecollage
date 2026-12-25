// At a void SDL_RenderPresent call, only the return PC, stack, fixed
// registers and the LP64D callee-saved registers survive the boundary.
// Capture before the C prologue can reuse any of them. The rest start zero.
.text
.globl SDL_RenderPresent
.type SDL_RenderPresent, @function
.hidden registers, present
SDL_RenderPresent:
    lla t0, registers
    .irp i,1,2,3,4,8,9,18,19,20,21,22,23,24,25,26,27
        sd x\i, 8*\i(t0)
    .endr
    .irp i,8,9,18,19,20,21,22,23,24,25,26,27
        fsd f\i, 8*(32+\i)(t0)
    .endr
    tail present
.size SDL_RenderPresent, .-SDL_RenderPresent
.section .note.GNU-stack,"",@progbits
