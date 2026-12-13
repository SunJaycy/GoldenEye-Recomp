/* The payload: xsdk's title layout (extern/xsdk/src/xsdk.ld) from a base of its own instead of 0x82000000, where
   the game's image is. tools/xex360/patch.py moves it to the first 64 KB page after the game's image, through the
   relocations --emit-relocs keeps, so the base here only has to keep the trampolines' branches to the game in reach
   (32 MB) while linking: GoldenEye's code is at 0x82000000-0x831xxxxx. */
OUTPUT_FORMAT("elf32-powerpc")
OUTPUT_ARCH(powerpc:common)
ENTRY(xsdk_start)
EXTERN(xsdk_start)

/* --defsym=GE360_LINK_BASE=... links elsewhere (the tests do). */
PROVIDE(GE360_LINK_BASE = 0x83400000);

SECTIONS
{
	. = GE360_LINK_BASE;
	ge360_payload_start = .;
	.rdata : {
		*(.rodata .rodata.* .gnu.linkonce.r.*)
		*(.sdata2 .sdata2.* .sbss2 .sbss2.*)
		*(.gcc_except_table .gcc_except_table.*)
	}
	.eh_frame : {
		__eh_frame_start = .;
		KEEP(*(.eh_frame))
		LONG(0)
	}

	. = ALIGN(0x10000);
	.text : {
		*(.text.xsdk_thunk_*)
		*(.text .text.*)
	}

	. = ALIGN(0x10000);
	.preinit_array : {
		__preinit_array_start = .;
		KEEP(*(.preinit_array))
		__preinit_array_end = .;
	}
	.init_array : {
		__init_array_start = .;
		KEEP(*(SORT_BY_INIT_PRIORITY(.init_array.*)))
		KEEP(*(.init_array))
		__init_array_end = .;
	}
	.fini_array : {
		__fini_array_start = .;
		KEEP(*(SORT_BY_INIT_PRIORITY(.fini_array.*)))
		KEEP(*(.fini_array))
		__fini_array_end = .;
	}
	.data : {
		*(.data .data.* .gnu.linkonce.d.*)
		*(.sdata .sdata.*)
	}
	.bss : {
		*(.sbss .sbss.* .bss .bss.* COMMON)
	}

	. = ALIGN(0x10000);
	.jit : {
		xsdk_jit_start = .;
		KEEP(*(.jit .jit.*))
		xsdk_jit_end = .;
	}
	ge360_payload_end = .;

	.xsdk.imports 0 : {
		KEEP(*(.xsdk.imports))
	}

	/DISCARD/ : {
		*(.comment .note.* .gnu.attributes)
	}
}
