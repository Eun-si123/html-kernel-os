#ifndef HTMLK_USER_RUNTIME_ABI_H
#define HTMLK_USER_RUNTIME_ABI_H
/* Experimental INT80 numeric ABI for the opt-in dual runtime. Inputs:
 * RAX selector, RDI handle/index, RSI message. Results in RAX; successful
 * receive also sets RDX; wait sets RDX outcome and RSI exit code.
 * All other registers retain their values. No user pointers. */
enum {
    SYS_SELF=16, SYS_PEER=17, SYS_SPAWN=18, SYS_SEND=19, SYS_RECEIVE=20,
    SYS_YIELD=21, SYS_WAIT=22, SYS_CANCEL=23, SYS_RECEIVE_WAIT=24
};
enum { IPC_OK=0, IPC_INVALID=1, IPC_AGAIN=2 };
#endif
