"""The Xbox 360 build's hooks: ge_config.toml's [[midasm_hook]]s, each given a policy by hooks360.toml.

On the PC a midasm hook is a call ReXGlue's code generator writes into the recompiled C++. On the console the game's
own code runs, so a hook is a branch written over the instruction at its address, to a trampoline that saves every
register into a PPCContext, calls the hook with the registers it names, puts them back (with the hook's changes) and
goes on where the manifest says: the next instruction, after running the one it replaced; a jump address; or the
enclosing function's return. hooks360.toml says, for every hook name, which of three things the console does:

  skip    nothing: the hook stands in for something the console does itself (the code ReXGlue couldn't follow, the
          GPU and kernel timing the PC runtime emulates) or is the PC's own (keyboard, mouse)
  patch   writes one instruction word, as BeanTools' finalizer.c does, after checking the word it replaces
  native  a trampoline into the C++ function of that name (platform/xbox360/hooks)

A hook named in ge_config.toml with no policy fails the build, so a new PC hook can't go unnoticed on the console.

Outcomes, which the generated dispatch returns and the trampoline's tails follow, are those of ReXGlue's
emit_mid_asm_hook (rexglue-sdk src/codegen/builders/context.cpp): 0 for a void hook, 1 and 2 for a bool hook's true
and false.
"""

import json
import tomllib
from pathlib import Path

from .ppc import PatchError

# The PPCContext the trampolines fill (platform/xbox360/include/ge360/ppc_context.h checks these with static_assert).
CTX_GPR = 0
CTX_FPR = 256
CTX_VR = 512
CTX_CR = 1024
CTX_XER = 1028
CTX_LR = 1032
CTX_CTR = 1040
CTX_FPSCR = 1048
CTX_VSCR = 1056
CTX_BYTES = 1088

# A trampoline's frame on the game thread's stack: the 16-byte linkage area the hook's C++ (System V) may write its
# caller's LR save into, the context, then 2 KB the trampoline leaves alone above it. The game's prologues store
# registers below r1 before they move it (__savegprlr, __savefpr and the VMX128 savers: up to about 1.6 KB), so a hook
# placed inside a prologue mustn't write there.
FRAME_LINKAGE = 16
FRAME_RED_ZONE = 0x800
FRAME_BYTES = FRAME_LINKAGE + CTX_BYTES + FRAME_RED_ZONE

GPR_NAMES = {f"r{n}" for n in range(32)}
FPR_NAMES = {f"f{n}" for n in range(32)}
MODES = ("skip", "patch", "native")


def _load(path):
    with open(path, "rb") as handle:
        return tomllib.load(handle)


def load(manifest_path, policy_path):
    """[site], one per [[midasm_hook]], each with its policy; raises PatchError for anything left undecided."""
    manifest = _load(manifest_path)
    policies = _load(policy_path).get("hooks", {})
    sites = []
    used = set()
    seen = set()
    for entry in manifest.get("midasm_hook", []):
        name, address = entry["name"], entry["address"]
        if address in seen:
            raise PatchError(f"{manifest_path}: two hooks at {address:#010x}")
        seen.add(address)
        policy = policies.get(name)
        if policy is None:
            raise PatchError(f"{policy_path}: no policy for hook {name} ({address:#010x}); add [hooks.{name}] with "
                             f"mode = one of {', '.join(MODES)}")
        used.add(name)
        mode = policy.get("mode")
        if mode not in MODES:
            raise PatchError(f"{policy_path}: hooks.{name}.mode is {mode!r}, not one of {', '.join(MODES)}")
        site = {
            "name": name,
            "address": address,
            "mode": mode,
            "registers": list(entry.get("registers", [])),
            "after": bool(entry.get("after_instruction", False)),
            "return": bool(entry.get("return", False)),
            "return_on_true": bool(entry.get("return_on_true", False)),
            "return_on_false": bool(entry.get("return_on_false", False)),
            "jump": entry.get("jump_address", 0),
            "jump_on_true": entry.get("jump_address_on_true", 0),
            "jump_on_false": entry.get("jump_address_on_false", 0),
            "function": policy.get("function", name),
            "expect": policy.get("expect"),
            "expect_bl": policy.get("expect_bl"),
            "write": policy.get("write"),
            "why": policy.get("why", ""),
        }
        _check(site, policy_path)
        sites.append(site)
    unused = set(policies) - used
    if unused:
        raise PatchError(f"{policy_path}: policies for hooks ge_config.toml doesn't have: {', '.join(sorted(unused))}")
    for index, site in enumerate(s for s in sites if s["mode"] == "native"):
        site["index"] = index
    return sites


def _check(site, where):
    name = site["name"]
    conditional = bool(site["return_on_true"] or site["return_on_false"] or site["jump_on_true"]
                       or site["jump_on_false"])
    site["conditional"] = conditional
    if site["mode"] == "skip" and not site["why"]:
        raise PatchError(f"{where}: hooks.{name} is skipped without a why")
    if site["mode"] == "patch":
        if site["write"] is None or (site["expect"] is None and site["expect_bl"] is None):
            raise PatchError(f"{where}: hooks.{name} patches without both expect (or expect_bl) and write")
    if site["mode"] != "native":
        return
    for register in site["registers"]:
        if register not in GPR_NAMES | FPR_NAMES:
            raise PatchError(f"{where}: hooks.{name} names {register}; the console's hooks take r0-r31 and f0-f31")
    if site["after"] and (site["return"] or conditional):
        # ReXGlue allows it, but the instruction already ran: a return or jump after it is the same as one before
        # the next instruction, which is where the hook belongs.
        raise PatchError(f"{where}: hooks.{name} returns or jumps after its instruction; hook the next one instead")


def outcomes(site):
    """{outcome: tail} for the outcomes the dispatch can return. A tail is ("displaced",) to run the replaced
    instruction then go on, ("next",) to go on past it, ("jump", address), or ("return",)."""
    def tail(returns, jump):
        if returns:
            return ("return",)
        if jump:
            return ("jump", jump)
        return ("next",) if site["after"] else ("displaced",)

    if site["conditional"]:
        return {1: tail(site["return_on_true"], site["jump_on_true"]),
                2: tail(site["return_on_false"], site["jump_on_false"])}
    return {0: tail(site["return"], site["jump"])}


def needs_slot(site):
    """Whether the trampoline holds the instruction it replaces: an after hook always runs it first; a before hook
    runs it when some outcome goes on without jumping or returning."""
    return site["after"] or any(t == ("displaced",) for t in outcomes(site).values())


# --- generated sources -----------------------------------------------------------------------------------------------

GPR_MACROS = """// A game register is 64 bits. Under qemu-ppc, which has no 64-bit CPU for a 32-bit process, the tests build with
// GE360_GPR32 and keep the low words (at +4, big-endian), which is all a 32-bit test reads.
#ifdef GE360_GPR32
.macro GE360_STG r, off, base
\tstw\t\\r,\\off+4(\\base)
.endm
.macro GE360_LDG r, off, base
\tlwz\t\\r,\\off+4(\\base)
.endm
#else
.macro GE360_STG r, off, base
\tstd\t\\r,\\off(\\base)
.endm
.macro GE360_LDG r, off, base
\tld\t\\r,\\off(\\base)
.endm
#endif
"""


def _save_restore_macros():
    lines = [GPR_MACROS, f"\t.set\tGE360_FRAME, {FRAME_BYTES}", f"\t.set\tGE360_CTX, {FRAME_LINKAGE}", ""]
    lines += [".macro GE360_SAVE", "\tstwu\t1,-GE360_FRAME(1)", f"\tGE360_STG\t0,GE360_CTX+{CTX_GPR},1"]
    lines += [f"\tGE360_STG\t{n},GE360_CTX+{CTX_GPR + 8 * n},1" for n in range(2, 32)]
    lines += ["\taddi\t0,1,GE360_FRAME", f"\tGE360_STG\t0,GE360_CTX+{CTX_GPR + 8},1",
              "\tmflr\t0", f"\tGE360_STG\t0,GE360_CTX+{CTX_LR},1",
              "\tmfctr\t0", f"\tGE360_STG\t0,GE360_CTX+{CTX_CTR},1",
              "\tmfcr\t0", f"\tstw\t0,GE360_CTX+{CTX_CR}(1)",
              "\tmfxer\t0", f"\tstw\t0,GE360_CTX+{CTX_XER}(1)"]
    lines += [f"\tstfd\t{n},GE360_CTX+{CTX_FPR + 8 * n}(1)" for n in range(32)]
    lines += ["\tmffs\t0", f"\tstfd\t0,GE360_CTX+{CTX_FPSCR}(1)", f"\tlfd\t0,GE360_CTX+{CTX_FPR}(1)"]
    for n in range(32):
        lines += [f"\tli\t0,GE360_CTX+{CTX_VR + 16 * n}", f"\tstvx\t{n},1,0"]
    lines += ["\tmfvscr\t0", f"\tli\t0,GE360_CTX+{CTX_VSCR}", "\tstvx\t0,1,0",
              f"\tli\t0,GE360_CTX+{CTX_VR}", "\tlvx\t0,1,0", ".endm", ""]

    lines += [".macro GE360_RESTORE", f"\tli\t0,GE360_CTX+{CTX_VSCR}", "\tlvx\t0,1,0", "\tmtvscr\t0"]
    for n in range(32):
        lines += [f"\tli\t0,GE360_CTX+{CTX_VR + 16 * n}", f"\tlvx\t{n},1,0"]
    lines += [f"\tlfd\t0,GE360_CTX+{CTX_FPSCR}(1)", "\tmtfsf\t0xFF,0"]
    lines += [f"\tlfd\t{n},GE360_CTX+{CTX_FPR + 8 * n}(1)" for n in range(32)]
    lines += [f"\tGE360_LDG\t0,GE360_CTX+{CTX_LR},1", "\tmtlr\t0",
              f"\tGE360_LDG\t0,GE360_CTX+{CTX_CTR},1", "\tmtctr\t0",
              f"\tlwz\t0,GE360_CTX+{CTX_XER}(1)", "\tmtxer\t0"]
    lines += [f"\tGE360_LDG\t{n},GE360_CTX+{CTX_GPR + 8 * n},1" for n in range(2, 32)]
    lines += [f"\tlwz\t0,GE360_CTX+{CTX_CR}(1)", "\tmtcrf\t0xFF,0",
              f"\tGE360_LDG\t0,GE360_CTX+{CTX_GPR},1", "\taddi\t1,1,GE360_FRAME", ".endm", ""]
    return lines


def trampolines_asm(sites):
    native = [s for s in sites if s["mode"] == "native"]
    lines = ["// Generated by tools/xex360/hooks.py from ge_config.toml and platform/xbox360/hooks360.toml.",
             "// DO NOT EDIT. Each trampoline: (an after hook's replaced instruction,) save, call, restore, go on.",
             "// 64-bit GPR saves (the game's registers are 64 bits) and VMX: assembled with -Wa,-many.", ""]
    lines += _save_restore_macros()
    lines += ['\t.section\t.text.ge360_hooks,"ax",@progbits', "\t.balign\t16", ""]
    for site in native:
        i = site["index"]
        lines += [f"// {site['name']} at {site['address']:#010x}" + (" (after its instruction)" if site["after"] else ""),
                  f"\t.globl\tge360_tramp_{i}", f"\t.type\tge360_tramp_{i},@function", f"ge360_tramp_{i}:"]
        if site["after"]:
            lines += [f"\t.globl\tge360_slot_{i}", f"ge360_slot_{i}:", "\tnop", "\tnop", "\tnop"]
        lines += ["\tGE360_SAVE", "\taddi\t3,1,GE360_CTX", f"\tbl\tge360_hook_{i}"]
        tails = outcomes(site)
        if len(tails) > 1:
            lines += ["\tcmpwi\t0,3,1", f"\tbeq\t0,.Lge360_{i}_1", f"\tb\t.Lge360_{i}_2"]
        for outcome, tail in tails.items():
            lines += [f".Lge360_{i}_{outcome}:", "\tGE360_RESTORE"]
            if tail == ("displaced",):
                lines += [f"\tb\t.Lge360_{i}_slot"]
            elif tail[0] == "jump":
                lines += [f"\tb\t{game_symbol(tail[1])}"]
            else:  # next, or a return the patcher has checked is the epilogue that follows
                lines += [f"\tb\t{game_symbol(site['address'] + 4)}"]
        if not site["after"] and needs_slot(site):
            lines += [f"\t.globl\tge360_slot_{i}", f"ge360_slot_{i}:", f".Lge360_{i}_slot:", "\tnop", "\tnop",
                      "\tnop", f"\tb\t{game_symbol(site['address'] + 4)}"]
        lines += [f"\t.size\tge360_tramp_{i},.-ge360_tramp_{i}", ""]
    return "\n".join(lines) + "\n"


def game_symbol(address):
    """The assembler can't branch to a number, so each game address a trampoline goes back to is a symbol that
    game_symbols_ld defines; the branch is then a relocation the linker resolves and the patcher can move."""
    return f"ge360_at_{address:08X}"


def game_symbols_ld(sites):
    addresses = set()
    for site in sites:
        if site["mode"] != "native":
            continue
        addresses.add(site["address"] + 4)
        addresses.update(tail[1] for tail in outcomes(site).values() if tail[0] == "jump")
    lines = ["/* Generated by tools/xex360/hooks.py. DO NOT EDIT. The game addresses the trampolines branch to. */"]
    lines += [f"{game_symbol(address)} = {address:#010x};" for address in sorted(addresses)]
    return "\n".join(lines) + "\n"


def _parameters(site):
    return ["PPCContext& ctx"] + [f"PPCRegister& {r}" for r in site["registers"]]


def declarations_header(sites):
    lines = ["// Generated by tools/xex360/hooks.py. DO NOT EDIT.",
             "// The console's hooks, one per native policy in platform/xbox360/hooks360.toml: each takes the",
             "// trampoline's PPCContext and the registers ge_config.toml names, as references into it.",
             "#pragma once", "", "#include \"ge360/ppc_context.h\"", "", "namespace ge360::hooks {", ""]
    declared = set()
    for site in sites:
        if site["mode"] != "native" or site["function"] in declared:
            continue
        declared.add(site["function"])
        result = "bool" if site["conditional"] else "void"
        lines.append(f"{result} {site['function']}({', '.join(_parameters(site))});")
    lines += ["", "}  // namespace ge360::hooks", ""]
    return "\n".join(lines)


def dispatch_cpp(sites):
    lines = ["// Generated by tools/xex360/hooks.py. DO NOT EDIT.", "",
             "#include \"ge360_hooks_decl.h\"", "",
             f"static_assert(sizeof(PPCContext) == {CTX_BYTES});",
             f"static_assert(__builtin_offsetof(PPCContext, f0) == {CTX_FPR});",
             f"static_assert(__builtin_offsetof(PPCContext, v) == {CTX_VR});",
             f"static_assert(__builtin_offsetof(PPCContext, cr) == {CTX_CR});",
             f"static_assert(__builtin_offsetof(PPCContext, xer) == {CTX_XER});",
             f"static_assert(__builtin_offsetof(PPCContext, lr) == {CTX_LR});",
             f"static_assert(__builtin_offsetof(PPCContext, ctr) == {CTX_CTR});",
             f"static_assert(__builtin_offsetof(PPCContext, fpscr) == {CTX_FPSCR});",
             f"static_assert(__builtin_offsetof(PPCContext, vscr) == {CTX_VSCR});", ""]
    for site in sites:
        if site["mode"] != "native":
            continue
        arguments = ", ".join(["*c"] + [f"c->{r}" for r in site["registers"]])
        call = f"ge360::hooks::{site['function']}({arguments})"
        body = f"return {call} ? 1 : 2;" if site["conditional"] else f"{call};\n  return 0;"
        lines += [f"// {site['name']} at {site['address']:#010x}",
                  f"extern \"C\" int ge360_hook_{site['index']}(PPCContext* c) {{",
                  "  ge360::EnterHook enter(c);", f"  {body}", "}", ""]
    return "\n".join(lines)


def plan(sites):
    """What the patcher does at each address; travels with the payload in hooks.json."""
    entries = []
    for site in sites:
        entry = {key: site[key] for key in ("name", "address", "mode", "expect", "expect_bl", "write", "why")}
        if site["mode"] == "native":
            entry["trampoline"] = f"ge360_tramp_{site['index']}"
            entry["slot"] = f"ge360_slot_{site['index']}" if needs_slot(site) else None
            entry["returns"] = any(t == ("return",) for t in outcomes(site).values())
        entries.append(entry)
    return {"version": 1, "sites": entries}


def plan_text(plan_data):
    """The plan for the console's patcher (platform/xbox360/patcher), one site a line: address mode name expect
    expect_bl write trampoline slot returns why; "-" for none."""
    def field(value):
        return "-" if value is None else f"{value:#x}" if isinstance(value, int) else str(value)
    lines = ["# Generated by tools/xex360/hooks.py. DO NOT EDIT."]
    for site in plan_data["sites"]:
        lines.append(" ".join([f"{site['address']:#010x}", site["mode"], site["name"], field(site.get("expect")),
                               field(site.get("expect_bl")), field(site.get("write")), field(site.get("trampoline")),
                               field(site.get("slot")), "1" if site.get("returns") else "0", site.get("why", "")]).rstrip())
    return "\n".join(lines) + "\n"


def generate(manifest_path, policy_path, out_dir):
    sites = load(manifest_path, policy_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "ge360_trampolines.S": trampolines_asm(sites),
        "ge360_game_symbols.ld": game_symbols_ld(sites),
        "ge360_hooks_decl.h": declarations_header(sites),
        "ge360_dispatch.cpp": dispatch_cpp(sites),
        "hooks.json": json.dumps(plan(sites), indent=1) + "\n",
        "ge360_plan.txt": plan_text(plan(sites)),
    }
    for name, text in files.items():
        path = out / name
        if not path.exists() or path.read_text() != text:
            path.write_text(text)
    return sites


def main(argv=None):
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Generate the Xbox 360 hooks from ge_config.toml and hooks360.toml.")
    parser.add_argument("manifest", type=Path, help="ge_config.toml")
    parser.add_argument("policy", type=Path, help="platform/xbox360/hooks360.toml")
    parser.add_argument("out", type=Path, nargs="?", help="where to write the generated files")
    parser.add_argument("--check", action="store_true", help="only check that every hook has a policy")
    args = parser.parse_args(argv)
    try:
        sites = load(args.manifest, args.policy) if args.check else generate(args.manifest, args.policy, args.out)
    except PatchError as error:
        sys.exit(f"hooks: {error}")
    modes = {mode: sum(1 for s in sites if s["mode"] == mode) for mode in MODES}
    print(f"hooks: {len(sites)} in {args.manifest}: {modes['native']} native, {modes['patch']} patch, "
          f"{modes['skip']} skip")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
