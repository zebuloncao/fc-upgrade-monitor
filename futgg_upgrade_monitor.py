#!/usr/bin/env python3
"""
FUT.GG Upgrade Hub (简体中文) 自动监控、V5 2×2 网格出图与 Discord 推送脚本。

核心特性：
1. 监控 https://www.fut.gg/zh-cn/upgrade-hub/，采用「无限滚动懒加载」抓取（FUT.GG Upgrade Hub
   首屏默认只渲染 12 张卡，向下滚动才会继续加载后续卡片）：
   - 日常监控模式：向下滚动直到触达本地快照 (snapshots/upgrade_hub.json) 已记录的旧球员即停止；
   - 手动测试模式（FORCE_TEST_COUNT）：自动向下滚动直到凑够指定人数（如 36 人）。
2. 拦截页面广告域名 + 注入去遮挡清理脚本（移除所有 fixed/sticky 浮动视频广告、iframe 与 cookie 弹窗），
   并将目标卡面滚至视口正中央后截图，确保 100% 干净无广告遮挡。
3. 精准指纹去重：联合 player_id + 升级后总评 (after_ovr) + 比较链接 (compare_href) + 全部增量胶囊，
   彻底避免同一动态卡连续两次纯 +1 升级撞指纹。
4. 1:1 复刻定稿版 V5「FC动态卡升级」2×2 网格排版，角色与比赛风格胶囊统一深色底衬托官方图标，
   每张图最多 4 名球员自动分页，2x Retina 高清输出并推送到 Discord Webhook。
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, Route, sync_playwright

# ==============================================================================
# 基础配置
# ==============================================================================
UPGRADE_HUB_URL = os.getenv("FUTGG_UPGRADE_URL", "https://www.fut.gg/zh-cn/upgrade-hub/")
SNAPSHOT_PATH = Path(os.getenv("SNAPSHOT_PATH", "snapshots/upgrade_hub.json"))
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "out_upgrade_cards"))
LOGO_PATH = Path(os.getenv("FC_INFO_LOGO_PATH", "assets/fc_info_logo.png"))

DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
DISCORD_THREAD_ID = os.getenv("DISCORD_THREAD_ID", "").strip()

MAX_PLAYERS_PER_IMAGE = int(os.getenv("MAX_PLAYERS_PER_IMAGE", "4"))
MAX_SCROLL_ROUNDS = int(os.getenv("MAX_SCROLL_ROUNDS", "16"))
FORCE_TEST_COUNT = int(os.getenv("FORCE_TEST_COUNT", "0"))
INITIAL_PUSH_COUNT = int(os.getenv("INITIAL_PUSH_COUNT", "0"))
DRY_RUN = os.getenv("DRY_RUN", "false").lower() in ("1", "true", "yes")

BEIJING_TZ = timezone(timedelta(hours=8))

# 常见广告与悬浮视频贴片域名拦截列表（防止广告遮挡卡面截图）
AD_BLOCK_PATTERNS = (
    "googlesyndication.com",
    "doubleclick.net",
    "googleadservices.com",
    "adservice.google.",
    "playwire.com",
    "intergient.com",
    "nitropay.com",
    "snigelweb.com",
    "primis.tech",
    "vdo.ai",
    "connatix.com",
    "brid.tv",
    "ex.co",
    "adnxs.com",
    "pubmatic.com",
    "rubiconproject.com",
    "openx.net",
    "criteo.com",
    "amazon-adsystem.com",
    "imasdk.googleapis.com",
    "taboola.com",
    "outbrain.com",
    "3lift.com",
    "casalemedia.com",
    "indexww.com",
    "quantserve.com",
    "scorecardresearch.com",
)

# 内嵌 FC INFORMATION 官方绿色图标（若本地存在 assets/fc_info_logo.png 则优先读取本地文件）
DEFAULT_LOGO_B64 = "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"


def get_logo_data_uri() -> str:
    if LOGO_PATH.is_file():
        b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
        ext = LOGO_PATH.suffix.lower().lstrip(".") or "png"
        mime = "jpeg" if ext in ("jpg", "jpeg") else ext
        return f"data:image/{mime};base64,{b64}"
    return f"data:image/png;base64,{DEFAULT_LOGO_B64}"


def now_beijing() -> datetime:
    return datetime.now(BEIJING_TZ)


def block_ads_route(route: Route) -> None:
    url = route.request.url.lower()
    if any(pat in url for pat in AD_BLOCK_PATTERNS):
        route.abort()
        return
    route.continue_()


# ==============================================================================
# 快照读写与指纹计算
# ==============================================================================
def load_snapshot() -> dict[str, Any]:
    if not SNAPSHOT_PATH.is_file():
        return {"seen": {}, "updated_at": None}
    try:
        data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("seen"), dict):
            return data
    except Exception as exc:
        print(f"[WARN] 读取快照失败，将重置快照: {exc}", file=sys.stderr)
    return {"seen": {}, "updated_at": None}


def save_snapshot(snapshot: dict[str, Any]) -> None:
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    snapshot["updated_at"] = now_beijing().isoformat(timespec="seconds")
    SNAPSHOT_PATH.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def compute_fingerprint(
    player_id: str,
    after_ovr: str,
    compare_href: str,
    chip_texts: list[str],
) -> str:
    normalized = [re.sub(r"\s+", " ", t.strip()) for t in chip_texts if t.strip()]
    payload = f"{player_id}|ovr:{after_ovr.strip()}|cmp:{compare_href.strip()}|{'||'.join(sorted(normalized))}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ==============================================================================
# 页面去广告遮挡 & 无限滚动加载抓取
# ==============================================================================
CLEAN_OVERLAYS_JS = r"""
() => {
  // 隐藏所有视频广告、iframe 广告、悬浮弹窗与 fixed/sticky 遮挡物
  const selectors = [
    'iframe',
    'video',
    '[id*="ad-"]',
    '[id*="ads"]',
    '[id*="nitro"]',
    '[id*="playwire"]',
    '[id*="snigel"]',
    '[id*="primis"]',
    '[id*="consent"]',
    '[id*="cookie"]',
    '[class*="ad-container"]',
    '[class*="video-ad"]',
    '[class*="sticky-ad"]',
    '[class*="floating"]',
    '[class*="consent"]',
    '[class*="cookie"]',
    'header',
    'nav'
  ];
  for (const sel of selectors) {
    document.querySelectorAll(sel).forEach((el) => {
      if (el.tagName === 'HEADER' || el.tagName === 'NAV') {
        const st = window.getComputedStyle(el);
        if (st.position === 'fixed' || st.position === 'sticky') {
          el.style.setProperty('display', 'none', 'important');
        }
      } else {
        el.style.setProperty('display', 'none', 'important');
        el.style.setProperty('visibility', 'hidden', 'important');
      }
    });
  }
  // 兜底扫一遍所有 position: fixed / sticky 的高层覆盖元素
  document.querySelectorAll('div, aside, section').forEach((el) => {
    const st = window.getComputedStyle(el);
    if (st.position === 'fixed' || st.position === 'sticky') {
      const z = parseInt(st.zIndex || '0', 10);
      if (z >= 10 || el.querySelector('iframe, video')) {
        el.style.setProperty('display', 'none', 'important');
      }
    }
  });
}
"""

EXTRACT_CARDS_JS = r"""
() => {
  const candidates = [];
  const seenNodes = new Set();

  // 策略 1：以包含 /compare/ 或「比较 / Compare」按钮的祖先卡片块定位
  const compareEls = Array.from(document.querySelectorAll('a, button')).filter((el) => {
    const txt = (el.innerText || '').trim();
    const href = el.getAttribute('href') || '';
    return txt === '比较' || txt === 'Compare' || href.includes('/compare/');
  });

  for (const btn of compareEls) {
    let cur = btn.parentElement;
    let cardEl = null;
    for (let depth = 0; depth < 6 && cur; depth++) {
      const playerLinks = cur.querySelectorAll('a[href*="/players/"]');
      if (playerLinks.length >= 2) {
        cardEl = cur;
        break;
      }
      cur = cur.parentElement;
    }
    if (cardEl && !seenNodes.has(cardEl)) {
      seenNodes.add(cardEl);
      candidates.push(cardEl);
    }
  }

  // 策略 2：兜底查找任意含 2 个 /players/ 链接的卡片容器
  if (candidates.length === 0) {
    const allDivs = Array.from(document.querySelectorAll('article, section, div'));
    for (const el of allDivs) {
      if (el.children.length < 2) continue;
      const links = el.querySelectorAll('a[href*="/players/"]');
      if (links.length === 2 && el.innerText.includes('+')) {
        let alreadyChild = false;
        for (const s of seenNodes) {
          if (s.contains(el) || el.contains(s)) {
            alreadyChild = true;
            break;
          }
        }
        if (!alreadyChild) {
          seenNodes.add(el);
          candidates.push(el);
        }
      }
    }
  }

  function findChipIcon(el) {
    const direct = el.querySelector('svg, img');
    if (direct) {
      const r = direct.getBoundingClientRect();
      if (r.width >= 6 && r.height >= 6) return direct;
    }
    const subEls = Array.from(el.querySelectorAll('span, div, i'));
    for (const child of subEls) {
      const st = window.getComputedStyle(child);
      const hasBg = st.backgroundImage && st.backgroundImage !== 'none';
      const hasMask =
        (st.maskImage && st.maskImage !== 'none') ||
        (st.webkitMaskImage && st.webkitMaskImage !== 'none');
      if (hasBg || hasMask) {
        const r = child.getBoundingClientRect();
        if (r.width >= 8 && r.width <= 44 && r.height >= 8 && r.height <= 44) {
          return child;
        }
      }
    }
    return null;
  }

  function detectRoleLevel(el, iconEl, txt) {
    if (/\+\+\s*$/.test(txt)) return '++';
    if (/\+\s*$/.test(txt)) return '+';

    const attrs = [
      el.getAttribute('title') || '',
      el.getAttribute('aria-label') || '',
      (el.className || '').toString(),
      el.dataset ? JSON.stringify(el.dataset) : '',
    ];
    if (iconEl) {
      attrs.push(
        iconEl.getAttribute('alt') || '',
        iconEl.getAttribute('title') || '',
        iconEl.getAttribute('aria-label') || '',
        iconEl.getAttribute('src') || '',
        iconEl.getAttribute('currentSrc') || '',
        (iconEl.getAttribute('class') || ''),
        (iconEl.outerHTML || '').slice(0, 1500)
      );
    }
    const blob = attrs.join(' ').toLowerCase();

    // 1) 显式属性命中 ++（Role++）
    if (
      blob.includes('++') ||
      /plus[-_\s]?plus|double[-_\s]?plus|role[-_\s]?2|familiarity[-_\s]?2|level[-_\s]?2|plusplus/.test(blob)
    ) {
      return '++';
    }

    // 2) 检查内联 SVG 的几何结构（FUT.GG 的 Role+ 与 Role++ 都是绿色图标，区别在于 ++ 包含两个独立十字且偏宽）
    if (iconEl && iconEl.tagName && iconEl.tagName.toUpperCase() === 'SVG') {
      const paths = Array.from(iconEl.querySelectorAll('path')).filter((p) => {
        const fill = (p.getAttribute('fill') || '').toLowerCase();
        const op = parseFloat(p.getAttribute('opacity') || '1');
        return fill !== 'none' && op > 0.05;
      });
      const linesAndRects = iconEl.querySelectorAll('line, rect');

      // 统计独立闭合子路径数（每个闭合 Z 或独立多顶点 path 代表一个独立图形）
      let closedSubpaths = 0;
      let complexPaths = 0;
      for (const p of paths) {
        const d = p.getAttribute('d') || '';
        const zCount = (d.match(/[Zz]/g) || []).length;
        const mCount = (d.match(/[Mm]\s*-?\d/g) || []).length;
        closedSubpaths += Math.max(zCount, mCount);
        const cmdCount = (d.match(/[LlHhVvCcQq]/g) || []).length;
        if (cmdCount >= 6) complexPaths += 1;
      }

      // 检查 viewBox 或实际渲染尺寸是否明显宽于高（++ 图标通常由左大 + 和右上小 + 组成，宽高比 > 1.15）
      let isWide = false;
      const vb = (iconEl.getAttribute('viewBox') || '').trim().split(/[\s,]+/).map(Number);
      if (vb.length === 4 && vb[2] > 0 && vb[3] > 0 && vb[2] / vb[3] > 1.15) {
        isWide = true;
      } else {
        const rect = iconEl.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0 && rect.width / rect.height > 1.15) {
          isWide = true;
        }
      }

      if (complexPaths >= 2 || closedSubpaths >= 2 || linesAndRects.length >= 4 || isWide) {
        return '++';
      }

      const svgRaw = (iconEl.outerHTML || '').toLowerCase();
      const hasGreenOrGold =
        svgRaw.includes('#22c55e') ||
        svgRaw.includes('#10b981') ||
        svgRaw.includes('#4ade80') ||
        svgRaw.includes('#00d26a') ||
        svgRaw.includes('#16a34a') ||
        svgRaw.includes('#eab308') ||
        svgRaw.includes('#facc15') ||
        svgRaw.includes('emerald') ||
        svgRaw.includes('green') ||
        svgRaw.includes('gold');
      if (hasGreenOrGold) return '+';
    }

    // 3) 若是 img 图标，检查渲染宽高比或文件名
    if (iconEl && iconEl.tagName && iconEl.tagName.toUpperCase() === 'IMG') {
      const rect = iconEl.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0 && rect.width / rect.height > 1.15) {
        return '++';
      }
    }

    // 4) 兜底命中单 +
    if (/role[-_\s]?plus|plus[-_\s]?role|familiarity[-_\s]?1|level[-_\s]?1|\bplus\b/.test(blob)) {
      return '+';
    }
    return '';
  }

  function detectGoldIcon(el, iconEl, txt) {
    if (txt.endsWith('+')) return true;
    const cls = (
      (el.className || '').toString() +
      ' ' +
      (iconEl ? (iconEl.getAttribute('class') || '') : '')
    ).toLowerCase();
    if (cls.includes('plus') || cls.includes('gold') || cls.includes('yellow') || cls.includes('amber')) {
      return true;
    }
    if (iconEl) {
      const raw = (iconEl.outerHTML || '').toLowerCase();
      if (
        raw.includes('#eab308') ||
        raw.includes('#facc15') ||
        raw.includes('#f59e0b') ||
        raw.includes('#ffd700') ||
        raw.includes('gold') ||
        raw.includes('plus')
      ) {
        return true;
      }
      const st = window.getComputedStyle(iconEl);
      const colorStr = `${st.color || ''} ${st.fill || ''}`.toLowerCase();
      const rgb = colorStr.match(/rgb\(\s*(\d+),\s*(\d+),\s*(\d+)\s*\)/);
      if (rgb) {
        const r = parseInt(rgb[1], 10);
        const g = parseInt(rgb[2], 10);
        const b = parseInt(rgb[3], 10);
        if (r >= 200 && g >= 150 && b <= 115) return true;
      }
    }
    return false;
  }

  const results = [];
  for (let idx = 0; idx < candidates.length; idx++) {
    const card = candidates[idx];
    const playerLinks = Array.from(card.querySelectorAll('a[href*="/players/"]'));
    if (playerLinks.length === 0) continue;

    // 右侧（最后一个）为升级后的卡面
    const afterLink = playerLinks[playerLinks.length - 1];
    const href = afterLink.getAttribute('href') || '';
    const idMatch = href.match(/\/players\/([^/?#]+)/);
    const playerId = idMatch ? idMatch[1] : `unknown_${idx}`;

    let shotTarget = afterLink;
    if (
      afterLink.parentElement &&
      afterLink.parentElement.querySelectorAll('a[href*="/players/"]').length === 1
    ) {
      shotTarget = afterLink.parentElement;
    }
    const shotAttr = `fc-upgrade-card-${idx}`;
    shotTarget.setAttribute('data-fc-shot', shotAttr);

    // 提取球员名
    let playerName = '';
    const imgs = Array.from(afterLink.querySelectorAll('img'));
    for (const im of imgs) {
      const alt = (im.getAttribute('alt') || '').trim();
      if (alt && alt.length >= 2 && alt.length <= 40 && !/flag|club|league|nation|badge/i.test(alt)) {
        playerName = alt.replace(/\s+\d{2}\s*$/, '').trim();
        break;
      }
    }
    if (!playerName) {
      const slugMatch = href.match(/\/players\/\d+-([^/?#]+)/);
      if (slugMatch) {
        playerName = slugMatch[1]
          .split('-')
          .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ''))
          .join(' ');
      } else {
        playerName = playerId;
      }
    }

    // 提取底部的增量变化胶囊
    const chips = [];
    const chipSeen = new Set();

    const possibleChips = Array.from(card.querySelectorAll('div, span, li')).filter((el) => {
      if (afterLink.contains(el)) return false;
      if (playerLinks[0] && playerLinks[0].contains(el)) return false;
      if (shotTarget.contains(el)) return false;
      const txt = (el.innerText || '').trim();
      if (!txt || txt.length > 48) return false;
      if (txt === '比较' || txt === 'Compare' || txt === '新' || txt === 'NEW') return false;
      const childBlocks = Array.from(el.children).filter(
        (c) => !['SVG', 'IMG', 'PATH'].includes(c.tagName.toUpperCase()) && (c.innerText || '').trim().length > 0
      );
      if (childBlocks.length > 2) return false;
      const style = window.getComputedStyle(el);
      const hasBorderOrBg =
        (style.borderWidth && parseFloat(style.borderWidth) > 0) ||
        (style.backgroundColor && style.backgroundColor !== 'rgba(0, 0, 0, 0)' && style.backgroundColor !== 'transparent');
      const hasIcon = Boolean(findChipIcon(el));
      const looksLikeDelta = /^[+\-]\d+/.test(txt) || txt.includes('→') || txt.includes('->') || hasIcon;
      return hasBorderOrBg && looksLikeDelta;
    });

    for (const el of possibleChips) {
      const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!txt || chipSeen.has(txt)) continue;

      const containsOther = possibleChips.some((other) => other !== el && el.contains(other));
      if (containsOther) continue;

      chipSeen.add(txt);

      const iconEl = findChipIcon(el);
      let iconAttr = '';
      if (iconEl) {
        iconAttr = `fc-icon-${idx}-${chips.length}`;
        iconEl.setAttribute('data-fc-icon', iconAttr);
      }

      chips.push({
        text: txt,
        icon_attr: iconAttr,
        has_icon: Boolean(iconEl),
        is_gold: detectGoldIcon(el, iconEl, txt),
        role_level: detectRoleLevel(el, iconEl, txt),
      });
    }

    if (chips.length === 0) continue;

    // 提取「比较」按钮链接（含精确前后版本 ID）与升级后总评 OVR
    const compareAnchor = card.querySelector('a[href*="/compare/"]');
    const compareHref = compareAnchor ? (compareAnchor.getAttribute('href') || '').trim() : '';

    let afterOvr = '';
    const afterText = (afterLink.innerText || '').trim();
    const ovrFromText = afterText.match(/\b([4-9]\d)\b/);
    if (ovrFromText) {
      afterOvr = ovrFromText[1];
    } else {
      for (const im of imgs) {
        const alt = (im.getAttribute('alt') || '').trim();
        const m = alt.match(/\b([4-9]\d)\s*$/);
        if (m) {
          afterOvr = m[1];
          break;
        }
      }
    }

    results.push({
      player_id: playerId,
      player_name: playerName,
      player_url: href.startsWith('http') ? href : `https://www.fut.gg${href}`,
      after_ovr: afterOvr,
      compare_href: compareHref,
      shot_attr: shotAttr,
      chips,
    });
  }

  return results;
}
"""


def classify_chip(chip: dict[str, Any]) -> str:
    """将提取到的增量胶囊归类到对应的视觉样式类。"""
    text = chip["text"].strip()
    upper = text.upper()

    if re.match(r"^[+\-]\d+\s*OVR$", upper):
        return "ovr"
    if re.match(r"^[+\-]\d+\s*(PAC|SHO|PAS|DRI|DEF|PHY|SM|WF|花式|逆足|速度|射门|传球|盘带|防守|身体)$", upper):
        return "stat"
    if "→" in text or "->" in text:
        if re.search(r"\d[\d,]*\s*(?:→|->)\s*\d[\d,]*", text):
            return "score"
        return "rarity"
    # 角色/位置相关胶囊（如 RB 边后卫、CAM 影子前锋+、CAM 影子前锋++）
    if re.match(r"^(ST|CF|LW|RW|LM|RM|CAM|CM|CDM|LB|RB|LWB|RWB|CB|GK)(\s|$|[\u4e00-\u9fff])", upper):
        lvl = chip.get("role_level", "")
        if lvl == "++":
            return "role_plusplus"
        if lvl == "+":
            return "role_plus"
        return "role"
    if chip.get("is_gold") or text.endswith("+") or "++" in text:
        return "ps_plus"
    if chip.get("has_icon"):
        return "ps"
    return "stat"


def enrich_cards(raw_cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    seen_fps: set[str] = set()
    for item in raw_cards:
        for chip in item["chips"]:
            chip["kind"] = classify_chip(chip)
        chip_texts = [f"{c['text']}{c.get('role_level', '')}" if c["kind"].startswith("role") and not c["text"].endswith("+") else c["text"] for c in item["chips"]]
        fp = compute_fingerprint(
            item["player_id"],
            item.get("after_ovr", ""),
            item.get("compare_href", ""),
            chip_texts,
        )
        if fp in seen_fps:
            continue
        seen_fps.add(fp)
        item["fingerprint"] = fp
        enriched.append(item)
    return enriched


def scrape_with_infinite_scroll(
    page: Page,
    seen: dict[str, Any],
    is_first_run: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    通过无限滚动触发 FUT.GG Upgrade Hub 懒加载卡片，直到凑满目标人数或触达旧快照。
    """
    print(f"[INFO] 正在访问 {UPGRADE_HUB_URL} ...")
    page.goto(UPGRADE_HUB_URL, wait_until="domcontentloaded", timeout=60_000)

    try:
        page.wait_for_selector('a[href*="/players/"]', timeout=30_000)
    except Exception:
        print("[WARN] 等待球员链接超时，尝试继续解析当前 DOM", file=sys.stderr)

    page.wait_for_timeout(1200)
    page.evaluate(CLEAN_OVERLAYS_JS)

    if FORCE_TEST_COUNT > 0:
        target_count = FORCE_TEST_COUNT
        max_rounds = max(MAX_SCROLL_ROUNDS, math.ceil(FORCE_TEST_COUNT / 6) + 4)
    elif is_first_run:
        # 首次静默建基线，滚 2 轮覆盖前 24 人左右
        target_count = max(24, INITIAL_PUSH_COUNT)
        max_rounds = 4
    else:
        target_count = 120
        max_rounds = MAX_SCROLL_ROUNDS

    cards: list[dict[str, Any]] = []
    stagnant_rounds = 0

    for round_idx in range(1, max_rounds + 1):
        # 每次先清理可能延迟弹出的广告遮挡层
        page.evaluate(CLEAN_OVERLAYS_JS)
        raw_cards = page.evaluate(EXTRACT_CARDS_JS)
        cards = enrich_cards(raw_cards)
        print(f"[INFO] 滚动第 {round_idx} 轮：当前已加载 {len(cards)} 条有效升级记录")

        # 停止条件 1：测试模式或首次建基线已凑够人数
        if (FORCE_TEST_COUNT > 0 or is_first_run) and len(cards) >= target_count:
            print(f"[INFO] 已加载 {len(cards)} 条，满足目标数量 ({target_count})，停止滚动")
            break

        # 停止条件 2：日常监控模式已触达本地快照中的旧记录
        if not FORCE_TEST_COUNT and not is_first_run and any(c["fingerprint"] in seen for c in cards):
            print("[INFO] 已触达本地快照基线，停止继续滚动")
            break

        prev_len = len(cards)

        # 尝试点击可能存在的「加载更多 / Load More」按钮，否则滚动到页面底部触发无限滚动
        clicked_more = page.evaluate(
            r"""() => {
              const btns = Array.from(document.querySelectorAll('button, a'));
              const moreBtn = btns.find((b) => {
                const t = (b.innerText || '').trim().toLowerCase();
                return t === '加载更多' || t === '显示更多' || t === 'load more' || t === 'show more';
              });
              if (moreBtn) {
                moreBtn.click();
                return true;
              }
              return false;
            }"""
        )
        if not clicked_more:
            # 分段滚动到底部，触发 IntersectionObserver 懒加载
            page.evaluate(
                """() => {
                  window.scrollTo(0, document.body.scrollHeight - 600);
                }"""
            )
            page.wait_for_timeout(600)
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")

        page.wait_for_timeout(1800)

        # 再次检测是否有新卡片加载出来
        new_len = len(enrich_cards(page.evaluate(EXTRACT_CARDS_JS)))
        if new_len <= prev_len:
            stagnant_rounds += 1
            if stagnant_rounds >= 2:
                print(f"[INFO] 连续 {stagnant_rounds} 轮未加载出更多卡片，已到达列表底部（共 {new_len} 条）")
                break
        else:
            stagnant_rounds = 0

    # 最终重新标记并解析一次，确保所有 DOM data-fc-shot / data-fc-icon 属性完整
    page.evaluate(CLEAN_OVERLAYS_JS)
    cards = enrich_cards(page.evaluate(EXTRACT_CARDS_JS))

    if FORCE_TEST_COUNT > 0:
        to_push = cards[:FORCE_TEST_COUNT]
    elif is_first_run:
        to_push = cards[:INITIAL_PUSH_COUNT] if INITIAL_PUSH_COUNT > 0 else []
    else:
        to_push = [c for c in cards if c["fingerprint"] not in seen]

    if to_push:
        print(f"[INFO] 共命中 {len(to_push)} 名待推送球员，开始无遮挡截取卡面与官方图标...")
        capture_card_and_icon_screenshots(page, to_push)

    return cards, to_push


def capture_card_and_icon_screenshots(page: Page, items: list[dict[str, Any]]) -> None:
    """将每个卡面滚到视口中央、隐藏所有悬浮遮挡层后再截取卡面与透明底官方图标。"""
    page.evaluate(CLEAN_OVERLAYS_JS)

    for item in items:
        shot_attr = item["shot_attr"]
        locator = page.locator(f'[data-fc-shot="{shot_attr}"]').first
        try:
            # 滚动到视口正中央，彻底避开顶部栏和底部栏
            locator.evaluate("el => el.scrollIntoView({block: 'center', inline: 'center'})")
            page.wait_for_timeout(180)
            page.evaluate(CLEAN_OVERLAYS_JS)
            png_bytes = locator.screenshot(type="png")
            b64 = base64.b64encode(png_bytes).decode("ascii")
            item["card_img_data_uri"] = f"data:image/png;base64,{b64}"
        except Exception as exc:
            print(f"[WARN] 截取卡面失败 ({item['player_name']}): {exc}", file=sys.stderr)
            item["card_img_data_uri"] = ""

        for chip in item["chips"]:
            icon_attr = chip.get("icon_attr", "")
            chip["icon_data_uri"] = ""
            if not icon_attr or chip.get("kind", "").startswith("role"):
                continue
            icon_loc = page.locator(f'[data-fc-icon="{icon_attr}"]').first
            try:
                icon_loc.evaluate("el => el.scrollIntoView({block: 'center', inline: 'center'})")
                # 临时清掉图标自身背景色，配合 omit_background=True 保证干净透明
                icon_loc.evaluate("el => { el.style.background = 'transparent'; }")
                icon_bytes = icon_loc.screenshot(type="png", omit_background=True)
                icon_b64 = base64.b64encode(icon_bytes).decode("ascii")
                chip["icon_data_uri"] = f"data:image/png;base64,{icon_b64}"
            except Exception as exc:
                print(
                    f"[WARN] 截取图标失败 ({item['player_name']} - {chip['text']}): {exc}",
                    file=sys.stderr,
                )


# ==============================================================================
# V5 2×2 网格版 HTML 生成与 Playwright 高清出图
# ==============================================================================
CARD_CSS = """
:root {
  --canvas-bg: #f4f6f5;
  --header-bg: #111315;
  --card-bg: #ffffff;
  --card-border: #e3e7e5;
  --ink: #111418;
  --green: #00d26a;
  --green-deep: #047857;
  --yellow: #facc15;
}

* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}

html, body {
  background: var(--canvas-bg);
  font-family: "Noto Sans CJK SC", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif;
  -webkit-font-smoothing: antialiased;
}

.card-canvas {
  width: 720px;
  background: var(--canvas-bg);
  border-radius: 0;
  overflow: hidden;
  color: var(--ink);
}

.canvas-header {
  background: var(--header-bg);
  padding: 20px 22px 18px;
  color: #ffffff;
  position: relative;
}

.canvas-header::before {
  content: "";
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  height: 5px;
  background: linear-gradient(90deg, #00e064 0%, #7ee836 58%, #facc15 100%);
}

.header-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}

.header-left h1 {
  font-size: 34px;
  font-weight: 900;
  letter-spacing: -0.01em;
  line-height: 1.18;
  color: #ffffff;
  margin-bottom: 10px;
}

.pills-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.pill-date {
  display: inline-flex;
  align-items: center;
  padding: 5px 13px;
  border-radius: 8px;
  background: #1b2421;
  border: 1px solid #2b3833;
  color: #e5e7eb;
  font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
  font-size: 14px;
  font-weight: 600;
}

.pill-count {
  display: inline-flex;
  align-items: center;
  padding: 5px 13px;
  border-radius: 8px;
  background: #facc15;
  color: #111315;
  font-size: 14px;
  font-weight: 800;
}

.header-brand {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.brand-logo-img {
  width: 56px;
  height: 56px;
  border-radius: 13px;
  display: block;
  object-fit: cover;
}

.brand-logo-text {
  font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
  font-size: 13px;
  font-weight: 700;
  color: #e5e7eb;
  letter-spacing: 0.06em;
}

/* 2×2 网格主体 */
.canvas-body {
  padding: 14px 16px 16px;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  align-items: stretch;
}

.canvas-body.single-item {
  grid-template-columns: minmax(0, 380px);
  justify-content: center;
}

/* 单个 2×2 卡片：上深色卡面展示区 → 中居中球员名 → 下增量胶囊 */
.grid-card {
  background: var(--card-bg);
  border: 1px solid var(--card-border);
  border-radius: 14px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.grid-card-stage {
  background: linear-gradient(180deg, #161822 0%, #1c1f2e 100%);
  padding: 12px 14px 10px;
  display: flex;
  justify-content: center;
  align-items: center;
}

.grid-card-art {
  width: 186px;
  max-width: 100%;
}

.grid-card-art img {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 6px;
}

.grid-card-head {
  padding: 10px 14px 8px;
  border-bottom: 1px solid #edf0ef;
  display: flex;
  align-items: center;
  justify-content: center;
}

.grid-player-name {
  font-size: 20px;
  font-weight: 900;
  color: var(--ink);
  line-height: 1.2;
  letter-spacing: -0.01em;
  text-align: center;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.grid-card-deltas {
  padding: 11px 12px 12px;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  align-content: flex-start;
  gap: 6px;
  flex: 1;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 5px 9px;
  border-radius: 7px;
  font-size: 12.5px;
  font-weight: 700;
  line-height: 1.2;
  font-family: "JetBrains Mono", "Noto Sans CJK SC", "Noto Sans SC", sans-serif;
}

.chip img {
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  object-fit: contain;
  display: block;
}

.chip-ovr {
  background: #e6f9ef;
  color: #047857;
  border: 1px solid #a7f3d0;
}

.chip-stat {
  background: #f6f8f7;
  color: #1f2937;
  border: 1px solid #dce2df;
  font-size: 12px;
  padding: 5px 7.5px;
}

.chip-stat .plus {
  color: var(--green-deep);
  font-weight: 800;
}

.chip-ps {
  background: #181a24;
  color: #ffffff;
  border: 1px solid #2d3142;
}

.chip-ps-plus {
  background: #181a24;
  color: #fde68a;
  border: 1.5px solid #eab308;
}

.chip-score {
  background: #f0fdf6;
  color: #065f46;
  border: 1px solid #bbf7d0;
}

.chip-rarity {
  background: #181a24;
  color: #e9d5ff;
  border: 1px solid #6d28d9;
}

/* 角色胶囊保持低调浅灰底（不抢主视觉、不加前置 icon），用清晰的 + / ++ 文字标明等级 */
.chip-role,
.chip-role-plus,
.chip-role-plusplus {
  background: #f6f8f7;
  color: #1f2937;
  border: 1px solid #dce2df;
  font-size: 12px;
  padding: 5px 8px;
}

.role-badge-plus {
  color: #047857;
  font-weight: 800;
  margin-left: 1px;
}

.role-badge-plusplus {
  color: #b45309;
  font-weight: 900;
  margin-left: 1px;
}

.canvas-footer {
  background: #ffffff;
  border-top: 1px solid #e5e7eb;
  padding: 12px 22px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-family: "JetBrains Mono", "Noto Sans CJK SC", sans-serif;
}

.footer-brand {
  font-size: 14px;
  font-weight: 800;
  color: #374151;
  letter-spacing: 0.03em;
}

.footer-page {
  font-size: 14px;
  font-weight: 700;
  color: #6b7280;
}
"""


def render_chip_html(chip: dict[str, Any]) -> str:
    kind = chip["kind"]
    raw_text = chip["text"].strip()
    safe_text = html.escape(raw_text)

    icon_html = ""
    if chip.get("icon_data_uri"):
        icon_html = f'<img src="{chip["icon_data_uri"]}" alt="">'

    if kind == "ovr":
        return f'<span class="chip chip-ovr">{safe_text}</span>'
    if kind == "stat":
        m = re.match(r"^([+\-]\d+)\s*(.+)$", raw_text)
        if m:
            num_part = html.escape(m.group(1))
            label_part = html.escape(m.group(2))
            return f'<span class="chip chip-stat"><span class="plus">{num_part}</span> {label_part}</span>'
        return f'<span class="chip chip-stat">{safe_text}</span>'
    if kind == "ps_plus":
        display_text = safe_text if raw_text.endswith("+") else f"{safe_text}+"
        return f'<span class="chip chip-ps-plus">{icon_html}{display_text}</span>'
    if kind == "ps":
        return f'<span class="chip chip-ps">{icon_html}{safe_text}</span>'
    if kind == "score":
        return f'<span class="chip chip-score">{icon_html}{safe_text}</span>'
    if kind == "rarity":
        return f'<span class="chip chip-rarity">{icon_html}{safe_text}</span>'
    if kind == "role_plusplus":
        clean_name = html.escape(re.sub(r"\+\+?$", "", raw_text).strip())
        return f'<span class="chip chip-role-plusplus">{clean_name}<span class="role-badge-plusplus">++</span></span>'
    if kind == "role_plus":
        clean_name = html.escape(re.sub(r"\+$", "", raw_text).strip())
        return f'<span class="chip chip-role-plus">{clean_name}<span class="role-badge-plus">+</span></span>'
    return f'<span class="chip chip-role">{safe_text}</span>'


def build_page_html(
    players: list[dict[str, Any]],
    total_count: int,
    date_str: str,
    page_idx: int,
    total_pages: int,
    logo_uri: str,
) -> str:
    cards_html: list[str] = []
    for p in players:
        chips_html = "".join(render_chip_html(c) for c in p["chips"])
        img_tag = (
            f'<img src="{p["card_img_data_uri"]}" alt="{html.escape(p["player_name"])}">'
            if p.get("card_img_data_uri")
            else f'<div style="color:#9ca3af;font-size:12px;text-align:center;padding:56px 8px;">{html.escape(p["player_name"])}</div>'
        )
        cards_html.append(
            f"""
            <div class="grid-card">
              <div class="grid-card-stage">
                <div class="grid-card-art">{img_tag}</div>
              </div>
              <div class="grid-card-head">
                <div class="grid-player-name">{html.escape(p["player_name"])}</div>
              </div>
              <div class="grid-card-deltas">{chips_html}</div>
            </div>
            """
        )

    body_cls = "canvas-body single-item" if len(players) == 1 else "canvas-body"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>{CARD_CSS}</style>
</head>
<body>
  <div class="card-canvas" id="capture-root">
    <div class="canvas-header">
      <div class="header-row">
        <div class="header-left">
          <h1>FC动态卡升级</h1>
          <div class="pills-row">
            <span class="pill-date">{html.escape(date_str)}</span>
            <span class="pill-count">共 {total_count} 名球员</span>
          </div>
        </div>
        <div class="header-brand">
          <img class="brand-logo-img" src="{logo_uri}" alt="FC INFO">
          <span class="brand-logo-text">FC INFO</span>
        </div>
      </div>
    </div>
    <div class="{body_cls}">
      {"".join(cards_html)}
    </div>
    <div class="canvas-footer">
      <span class="footer-brand">FC INFO</span>
      <span class="footer-page">{page_idx} / {total_pages}</span>
    </div>
  </div>
</body>
</html>
"""


def render_png_pages(
    render_page: Page,
    new_players: list[dict[str, Any]],
    date_str: str,
) -> list[Path]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    logo_uri = get_logo_data_uri()
    total_count = len(new_players)
    total_pages = math.ceil(total_count / MAX_PLAYERS_PER_IMAGE)
    png_paths: list[Path] = []

    for idx in range(total_pages):
        chunk = new_players[idx * MAX_PLAYERS_PER_IMAGE : (idx + 1) * MAX_PLAYERS_PER_IMAGE]
        page_html = build_page_html(
            players=chunk,
            total_count=total_count,
            date_str=date_str,
            page_idx=idx + 1,
            total_pages=total_pages,
            logo_uri=logo_uri,
        )
        render_page.set_content(page_html, wait_until="load")
        render_page.evaluate(
            """async () => {
              const imgs = Array.from(document.querySelectorAll('img'));
              await Promise.all(imgs.map((img) => img.decode().catch(() => {})));
            }"""
        )
        render_page.wait_for_timeout(150)
        out_path = OUTPUT_DIR / f"fc_upgrade_{date_str.replace('/', '')}_p{idx + 1}.png"
        render_page.locator("#capture-root").screenshot(path=str(out_path), type="png")
        png_paths.append(out_path)
        print(f"[INFO] 已渲染 2×2 卡片图片: {out_path}")

    return png_paths


# ==============================================================================
# Discord Webhook 多图推送
# ==============================================================================
def post_to_discord(png_paths: list[Path], total_players: int, date_str: str) -> None:
    if DRY_RUN:
        print(f"[INFO] DRY_RUN=true，跳过 Discord 推送，图片已保存至 {OUTPUT_DIR}/")
        return
    if not DISCORD_WEBHOOK_URL:
        raise RuntimeError("未设置 DISCORD_WEBHOOK_URL 环境变量，无法推送到 Discord")

    url = DISCORD_WEBHOOK_URL
    if DISCORD_THREAD_ID:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}thread_id={urllib.parse.quote(DISCORD_THREAD_ID)}"

    batch_size = 4
    total_images = len(png_paths)
    for start in range(0, total_images, batch_size):
        batch = png_paths[start : start + batch_size]
        boundary = f"----FCInfoBoundary{hashlib.md5(str(now_beijing()).encode()).hexdigest()[:12]}"

        content = (
            f"⚡ **FC动态卡升级**（{date_str} · 共 {total_players} 名球员，{total_images} 张图）"
            if start == 0
            else ""
        )
        payload = {"content": content}

        body_parts: list[bytes] = []
        body_parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="payload_json"\r\n'
            f"Content-Type: application/json\r\n\r\n"
            f"{json.dumps(payload, ensure_ascii=False)}\r\n".encode("utf-8")
        )

        for i, p in enumerate(batch):
            data = p.read_bytes()
            body_parts.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="files[{i}]"; filename="{p.name}"\r\n'
                f"Content-Type: image/png\r\n\r\n".encode("utf-8")
                + data
                + b"\r\n"
            )
        body_parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(body_parts)

        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "FCInfo-UpgradeMonitor/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                print(f"[INFO] Discord 推送成功 (HTTP {resp.status})，本批发送 {len(batch)} 张图")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Discord Webhook 失败 (HTTP {exc.code}): {err_body}") from exc


# ==============================================================================
# 主流程
# ==============================================================================
def main() -> int:
    snapshot = load_snapshot()
    seen: dict[str, Any] = snapshot["seen"]
    is_first_run = len(seen) == 0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            device_scale_factor=2,
            locale="zh-CN",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        # 在浏览器上下文层拦截广告域名，防止悬浮视频广告遮挡卡面
        context.route("**/*", block_ads_route)
        page = context.new_page()

        try:
            all_cards, to_push = scrape_with_infinite_scroll(page, seen, is_first_run)
            if not all_cards:
                print("[WARN] 本次未抓取到任何升级记录，跳过更新快照与推送")
                return 0

            if to_push:
                print(f"[INFO] 共命中 {len(to_push)} 名待推送球员，开始渲染 V5 2×2 卡片...")
                render_page = context.new_page()
                render_page.set_viewport_size({"width": 720, "height": 1200})
                date_str = now_beijing().strftime("%Y/%m/%d")
                png_paths = render_png_pages(render_page, to_push, date_str)
                render_page.close()

                post_to_discord(png_paths, len(to_push), date_str)
            else:
                print("[INFO] 本次无新增动态卡升级，跳过出图与推送")

            if FORCE_TEST_COUNT == 0:
                now_iso = now_beijing().isoformat(timespec="seconds")
                changed = False
                for c in all_cards:
                    fp = c["fingerprint"]
                    if fp not in seen:
                        seen[fp] = {
                            "player_id": c["player_id"],
                            "player_name": c["player_name"],
                            "after_ovr": c.get("after_ovr", ""),
                            "compare_href": c.get("compare_href", ""),
                            "chips": [ch["text"] for ch in c["chips"]],
                            "first_seen_at": now_iso,
                        }
                        changed = True
                if changed or is_first_run:
                    save_snapshot(snapshot)
                    print(f"[INFO] 已更新快照: {SNAPSHOT_PATH}（累计 {len(seen)} 条）")
        finally:
            browser.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())