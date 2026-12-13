// void ge360_guest_call(PPCContext* ctx, uint32_t address)
//
// Runs the game's code at address with ctx's registers and writes back every register it returns with, as the PC's
// recompiled sub_XXXXXXXX(ctx, base) leaves ctx. All of them go in, not just the arguments: a continuation the PC
// manifest names (ge_cont_*) runs the rest of a function that reads its caller's registers.
//
// What stays the calling thread's own: r1 (the call gets a frame below this one; the context's r1 is the hook site's,
// above the trampoline frame this code runs on), r2 and r13 (the thread's), and the caller's non-volatile registers,
// which this saves whole, 64 bits, as xsdk's GCC does (tools/toolchain/gcc-xsdk.patch).
//
// The frame's bottom 0x60 bytes are left to the callee: the game's ABI lets a function store its arguments into its
// caller's frame, from 0x14 up.
//
// Offsets: tools/xex360/hooks.py (CTX_*); platform/xbox360/include/ge360/ppc_context.h checks them.

// Under qemu-ppc the tests build with GE360_GPR32 (tools/xex360/hooks.py, GPR_MACROS): low words only.
#ifdef GE360_GPR32
.macro STG r, off, base
	stw	\r,\off+4(\base)
.endm
.macro LDG r, off, base
	lwz	\r,\off+4(\base)
.endm
#else
.macro STG r, off, base
	std	\r,\off(\base)
.endm
.macro LDG r, off, base
	ld	\r,\off(\base)
.endm
#endif

	.set	CTX_GPR, 0
	.set	CTX_FPR, 256
	.set	CTX_CR, 1024
	.set	CTX_XER, 1028
	.set	CTX_CTR, 1040

	.set	GC_HOME, 0x60
	.set	GC_GPR, GC_HOME			// r14-r31, 18 x 8
	.set	GC_FPR, GC_GPR + 18 * 8		// f14-f31, 18 x 8
	.set	GC_CR, GC_FPR + 18 * 8
	.set	GC_CTX, GC_CR + 4
	.set	GC_R2, GC_CTX + 4
	.set	GC_SCRATCH, GC_R2 + 8
	.set	GC_FRAME, (GC_SCRATCH + 8 + 15) & ~15

	.section .text.ge360_guest_call,"ax",@progbits
	.balign	16
	.globl	ge360_guest_call
	.type	ge360_guest_call,@function
ge360_guest_call:
	stwu	1,-GC_FRAME(1)
	mflr	0
	stw	0,GC_FRAME+4(1)
	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	STG	\n,GC_GPR+(\n-14)*8,1
	stfd	\n,GC_FPR+(\n-14)*8(1)
	.endr
	mfcr	0
	stw	0,GC_CR(1)
	stw	3,GC_CTX(1)
	STG	2,GC_R2,1
	mtctr	4

	// In: everything but r1, r2, r13 and CTR (which holds the address).
	lwz	0,CTX_CR(3)
	mtcrf	0xFF,0
	lwz	0,CTX_XER(3)
	mtxer	0
	.irp	n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	lfd	\n,CTX_FPR+\n*8(3)
	.endr
	LDG	0,CTX_GPR,3
	.irp	n,4,5,6,7,8,9,10,11,12,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	LDG	\n,CTX_GPR+\n*8,3
	.endr
	LDG	3,CTX_GPR+3*8,3
	bctrl

	// Out: every register the call could have left changed.
	STG	12,GC_SCRATCH,1
	lwz	12,GC_CTX(1)
	STG	0,CTX_GPR,12
	.irp	n,3,4,5,6,7,8,9,10,11,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	STG	\n,CTX_GPR+\n*8,12
	.endr
	LDG	0,GC_SCRATCH,1
	STG	0,CTX_GPR+12*8,12
	mfcr	0
	stw	0,CTX_CR(12)
	mfxer	0
	stw	0,CTX_XER(12)
	mfctr	0
	STG	0,CTX_CTR,12
	.irp	n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	stfd	\n,CTX_FPR+\n*8(12)
	.endr

	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	LDG	\n,GC_GPR+(\n-14)*8,1
	lfd	\n,GC_FPR+(\n-14)*8(1)
	.endr
	LDG	2,GC_R2,1
	lwz	0,GC_CR(1)
	mtcrf	0xFF,0
	lwz	0,GC_FRAME+4(1)
	mtlr	0
	addi	1,1,GC_FRAME
	blr
	.size	ge360_guest_call,.-ge360_guest_call
