// BeanTools Community Edition's hack functions on the console: src/ge_hooks.cpp's ge_ce_* hooks, the same logic,
// with the game's memory read directly (ge360/guest.h) and its functions called through ge360::Call instead of the
// PC's recompiled sub_XXXXXXXX(ctx, base). The comments on each are in src/ge_hooks.cpp; keep the two in step.
//
// The CE fixes that are one instruction (door volume, beta string, blur, intro, MP character count) are
// written into the XEX by the patcher (platform/xbox360/hooks360.toml, mode = "patch"), as finalizer.c writes them.

#include <cmath>

#include "ge360/guest.h"
#include "ge360_hooks_decl.h"

namespace ge360::hooks {
namespace {

constexpr uint32_t GE_NET_FLAG = 0x830CAEA0u;  // byte: !=0 = network MP session

// The game's functions the hooks call (src/ge_hooks.cpp names them sub_<address>).
constexpr uint32_t kPlaySfx = 0x82144920u;        // sub_82144920
constexpr uint32_t kSfxActive = 0x82144970u;      // sub_82144970
constexpr uint32_t kSfxFree = 0x82144A08u;        // sub_82144A08
constexpr uint32_t kSfxSetLocation = 0x821448F8u; // sub_821448F8
constexpr uint32_t kCollisionRadius = 0x820B3E90u; // sub_820B3E90
constexpr uint32_t kMusicSaveContinuation = 0x82184E18u;  // ge_cont_82184E18
constexpr uint32_t kSfxSaveContinuation = 0x82184E48u;    // ge_cont_82184E48

void PlayAtLocation(PPCContext& ctx) {
  Call(ctx, kPlaySfx);
  const uint32_t buf = ctx.r3.u32;
  if (buf == 0) return;
  if (LD32(0x8272B424u) != 3u) return;
  if (LD32(0x82F1FA9Cu) == 0 && LD64(0x82F1FAA0u) == 0) return;
  const uint32_t cur = LD32(0x82F1FAACu);
  if (LD32(cur + 0x904u) == 0) return;
  const uint32_t coord = LD32(cur + 0x1ACu);
  ctx.r3.u32 = buf;
  ctx.r4.u32 = coord + 0x0Cu;
  Call(ctx, kSfxSetLocation);
  ctx.r3.u32 = buf;
}

}  // namespace

void ge_ce_audio_dist(PPCContext&, PPCRegister& r31) { ST32(r31.u32 + 0x5Cu, 0x45CB2000u); }

void ge_ce_near_clip(PPCContext&, PPCRegister& r11) { ST32(r11.u32 + 0x14u, 0x40000000u); }  // 2.0f

void ge_ce_mp_door(PPCContext&, PPCRegister& r11) {
  if (LD8(GE_NET_FLAG) != 0) r11.u32 = 0;
}

void ge_ce_mp_collision(PPCContext& ctx) {
  if (LD8(GE_NET_FLAG) == 0) Call(ctx, kCollisionRadius);
}

bool ge_ce_golden_gun(PPCContext&, PPCRegister& r11) {
  return LD32(0x82F61084u) == 3u && r11.u32 == 0x13u;
}

bool ge_ce_p2_fog(PPCContext&, PPCRegister& r3) {
  if (r3.s32 != 1) {
    r3.u32 = 2;
    return true;
  }
  return false;
}

void ge_ce_armor_fix(PPCContext&, PPCRegister& r30) {
  const uint32_t prop = r30.u32;
  if (LD8(prop + 3) != 0x15) return;
  const float f50 = LDF32(0x82000B90u);
  const float f1000 = LDF32(0x8200371Cu);
  float nearest = LDF32(0x82003F0Cu);
  const float px = LDF32(prop + 0x58u);
  const float py = LDF32(prop + 0x5Cu);
  const float pz = LDF32(prop + 0x60u);
  int pick = -1;
  for (int i = 0; i < 4; ++i) {
    const uint32_t pl = LD32(0x82F1FA98u + i * 4u);
    if (!pl) continue;
    const uint32_t coords = LD32(pl + 0x1ACu);
    const float dx = LDF32(coords + 0x0Cu) - px;
    const float dy = (LDF32(coords + 0x10u) - f50) - py;
    const float dz = LDF32(coords + 0x14u) - pz;
    const float test = std::sqrt(dx * dx + dy * dy + dz * dz);
    if (test < nearest) {
      nearest = test;
      pick = i;
    }
  }
  if (pick < 0 || nearest > f1000) return;
  const uint32_t winner = LD32(0x82F1FA98u + pick * 4u);
  STF32(winner + 0x1E8u, LDF32(prop + 0x84u));
}

void ge_ce_remote_weapon_sfx(PPCContext& ctx, PPCRegister& r11) {
  const uint32_t player = r11.u32;
  if (!player) return;
  if (LD32(0x830633ECu) != 0) return;
  if (LD32(player + 0x2044u) != 0) return;

  const PPCContext saved = ctx;  // the calls below clobber volatile registers; the game's function goes on after

  auto deactivate = [&](uint32_t slot) {
    const uint32_t buf = LD32(slot);
    if (!buf) return;
    ctx.r3.u32 = buf;
    Call(ctx, kSfxActive);
    if (ctx.r3.u32 == 0) return;
    ctx.r3.u32 = LD32(slot);
    Call(ctx, kSfxFree);
  };
  deactivate(player + 0x0AFCu);
  deactivate(player + 0x0B00u);

  const uint32_t weapon = LD32(player + 0x928u);
  const uint32_t entry = 0x82421968u + weapon * 0x38u;
  const uint32_t stats = LD32(entry + 0x0Cu);
  const uint32_t sound_id = stats ? LD16(stats + 0x26u) : 0;
  if (LD32(entry + 0x08u) == 0 && stats != 0 && static_cast<int32_t>(sound_id) <= 0x105) {
    ctx.r3.u32 = LD32(0x83064DE0u);
    ctx.r4.u32 = sound_id;
    ctx.r5.u32 = player + 0x0B00u;
    ctx.r6.u32 = LD32(0x83064DE8u);
    ctx.r7.u32 = 0x820036A8u;
    ctx.r8.u32 = 0x1461u;
    Call(ctx, kPlaySfx);
    const uint32_t buf = ctx.r3.u32;
    if (buf != 0 && LD32(0x8272B424u) == 3u) {
      ctx.r3.u32 = buf;
      ctx.r4.u32 = LD32(player + 0x01ACu) + 0x0Cu;
      Call(ctx, kSfxSetLocation);
    }
  }
  ctx = saved;
}

void ge_ce_sfx_3d(PPCContext& ctx) {
  ST32(0x824203ACu, 0);
  PlayAtLocation(ctx);
}

void ge_ce_gasp(PPCContext& ctx) {
  uint32_t model = 0;
  if (LD32(0x8272B424u) == 3u) {
    const bool mp = (LD32(0x82F1FA9Cu) != 0) || (LD64(0x82F1FAA0u) != 0);
    if (mp) {
      const uint32_t cur = LD32(0x82F1FAACu);
      if (LD32(cur + 0x904u) != 0) {
        const uint32_t chr = LD32(cur + 0x1ACu);
        if (chr) model = LD32(chr + 0x08u);
      }
    }
  }
  if (model != 0) {
    ST32(0x824203ACu, 1u);
    const uint32_t bodynum = LD8(model + 0x0Fu);
    const uint32_t gender = LD8(0x82729020u + bodynum * 0x24u + 0x18u);
    ctx.r5.u32 = 0;
    uint32_t arghid;
    if (gender == 0u) {
      int32_t i = static_cast<int32_t>(LD32(0x83062BF4u)) + 1;
      if (i > 2) i = 0;
      ST32(0x83062BF4u, static_cast<uint32_t>(i));
      arghid = static_cast<uint32_t>(i) + 0x0Du;
    } else {
      int32_t i = static_cast<int32_t>(LD32(0x83062BF8u)) + 1;
      if (i > 0x18) i = 0;
      ST32(0x83062BF8u, static_cast<uint32_t>(i));
      arghid = static_cast<uint32_t>(i) + 0x86u;
    }
    ctx.r4.u32 = arghid;
    PlayAtLocation(ctx);
  } else {
    ST32(0x824203ACu, 0u);
    Call(ctx, kPlaySfx);
  }
}

bool ge_ce_death_tune(PPCContext&) { return LD32(0x824203ACu) != 0u; }

void ge_ce_killtune_float(PPCContext&, PPCRegister& r11, PPCRegister& f1) {
  f1.f64 = static_cast<double>(LDF32(r11.u32 + 0x3A8u));
}

void ge_ce_watch_music_read(PPCContext&, PPCRegister& r3) { r3.u32 = LD8(r3.u32 + 0x295u) >> 1; }
void ge_ce_watch_sfx_read(PPCContext&, PPCRegister& r3) { r3.u32 = LD8(r3.u32 + 0x294u) >> 1; }

void ge_ce_watch_music_save(PPCContext& ctx) {
  ctx.r4.u32 = ctx.r4.u32 + ctx.r4.u32;
  Call(ctx, kMusicSaveContinuation);
}

void ge_ce_watch_sfx_save(PPCContext& ctx) {
  ctx.r4.u32 = ctx.r4.u32 + ctx.r4.u32;
  Call(ctx, kSfxSaveContinuation);
}

}  // namespace ge360::hooks
