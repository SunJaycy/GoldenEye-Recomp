// A stand-in for the game's code, for tests/run_hook_tests.py: one function per kind of hook site, each built so its
// result in r3 shows whether the hook ran, saw the right registers, and went on where the manifest says. Linked at
// 0x11000000, beside the test program (in a branch's reach), and patched as the real game is (tools/xex360/patch.py).
//
// The test hooks (hook_tests.cpp) say what each one does to the registers.

	.machine any
	.text

// before, void, the replaced instruction runs after the hook: (in + 1) + 0x55.
	.globl	fg_before
fg_before:
	.globl	SITE_before
SITE_before:
	addi	3,3,1		// the hook sets r4 = 0x55 and checks r3 is still `in`
	add	3,3,4
	blr

// after, void: the hook sees (in + 1) and doubles it.
	.globl	fg_after
fg_after:
	.globl	SITE_after
SITE_after:
	addi	3,3,1
	blr

// before, void, the replaced instruction is a bl: in + 1000 (hook) + 100 (fg_helper, through the relocated bl).
	.globl	fg_bl
fg_bl:
	mflr	0
	stwu	1,-16(1)
	stw	0,20(1)
	.globl	SITE_bl
SITE_bl:
	bl	fg_helper
	lwz	0,20(1)
	mtlr	0
	addi	1,1,16
	blr

	.globl	fg_helper
fg_helper:
	addi	3,3,100
	blr

// before, void, the replaced instruction is a beq: 7 when in == 0 (taken), 9 otherwise. The hook changes nothing but
// a counter, so CR must come back as the cmpwi left it.
	.globl	fg_bc
fg_bc:
	cmpwi	0,3,0
	.globl	SITE_bc
SITE_bc:
	beq	0,1f
	li	3,9
	blr
1:	li	3,7
	blr

// before, void, jump_address skips the replaced instruction: the hook sets r3 = 0x10, the target adds 0x200.
	.globl	fg_jump
fg_jump:
	.globl	SITE_jump
SITE_jump:
	li	3,1
	li	3,0x77		// never runs
	.globl	fg_jump_target
fg_jump_target:
	addi	3,3,0x200
	blr

// before, bool: true jumps to fg_cond_true (0xAA); false has no jump, so the replaced `li 3,1` runs: 1.
	.globl	fg_cond
fg_cond:
	.globl	SITE_cond
SITE_cond:
	li	3,1
	blr
	.globl	fg_cond_true
fg_cond_true:
	li	3,0xAA
	blr

// before, bool, both outcomes jump: true to +0x300, false to +0x400 (from in).
	.globl	fg_cond2
fg_cond2:
	.globl	SITE_cond2
SITE_cond2:
	li	3,0x77		// never runs
	.globl	fg_cond2_true
fg_cond2_true:
	addi	3,3,0x300
	blr
	.globl	fg_cond2_false
fg_cond2_false:
	addi	3,3,0x400
	blr

// before, void, return: the hook replaces the bl and the function returns through its own epilogue. The hook calls
// fg_helper itself, through ge360_guest_call, when in is odd: in + 100 for odd, in for even.
	.globl	fg_return
fg_return:
	mflr	0
	stwu	1,-32(1)
	stw	0,36(1)
	stw	31,28(1)
	li	31,0x1F1F
	.globl	SITE_return
SITE_return:
	bl	fg_helper
	lwz	31,28(1)
	lwz	0,36(1)
	mtlr	0
	addi	1,1,32
	blr

// before, void: every register the hook doesn't name comes back as it was. Fills r14-r31, f14-f31, CTR, XER and CR
// with values from in, passes the site, and stores them all at the buffer in r3.
	.globl	fg_regs
fg_regs:
	stwu	1,-160(1)
	mflr	0
	stw	0,164(1)
	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	stw	\n,(\n-14)*4+8(1)
	.endr
	mr	12,3
	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	addi	\n,4,\n
	.endr
	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	lfd	\n,0(5)
	fadd	\n,\n,\n
	.endr
	mtctr	4
	lis	0,0x2000	// XER[CA]
	mtxer	0
	lis	0,0x1234
	ori	0,0,0x5678
	mtcrf	0xFF,0
	li	0,0
	.globl	SITE_regs
SITE_regs:
	nop
	mfcr	0
	stw	0,0(12)
	mfctr	0
	stw	0,4(12)
	mfxer	0
	stw	0,8(12)
	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	stw	\n,12+(\n-14)*4(12)
	stfd	\n,88+(\n-14)*8(12)
	.endr
	.irp	n,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
	lwz	\n,(\n-14)*4+8(1)
	.endr
	lwz	0,164(1)
	mtlr	0
	addi	1,1,160
	blr

// For ge360_guest_call directly: reads its caller's r30 and r4, as a continuation would, and changes r30.
	.globl	fg_callee
fg_callee:
	add	3,3,4
	add	3,3,30
	li	30,0x3030
	blr
