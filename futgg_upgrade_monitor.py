#!/usr/bin/env python3
"""
FUT.GG Upgrade Hub (简体中文) 自动监控、V4 风格出图与 Discord 推送脚本。

核心特性：
1. 监控 https://www.fut.gg/zh-cn/upgrade-hub/，基于本地快照 (snapshots/upgrade_hub.json) 做精准 Diff，
   不依赖网页端静态 SSR 的「新」角标。
2. 直接通过 Playwright 截取右侧「升级后卡面」DOM 元素，并原样提取官方比赛风格（区分普通/金色+）、
   物品分数绿宝石、物品稀有度变更的原生 <svg>/<img> 图标。
3. 1:1 复刻 FC INFO「FC动态卡升级」V4 视觉规范（直角画布防白边、顶栏绿黄渐变条、无卡片左绿条、
   固定上对齐球员名、每张图最多 4 名球员自动分页、2x Retina 高清输出）。
4. 通过 Discord Webhook 批量发送图片；支持 FORCE_TEST_COUNT 与 DRY_RUN 调试模式。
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

from playwright.sync_api import Page, sync_playwright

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
MAX_CARDS_TO_SCAN = int(os.getenv("MAX_CARDS_TO_SCAN", "40"))
FORCE_TEST_COUNT = int(os.getenv("FORCE_TEST_COUNT", "0"))
INITIAL_PUSH_COUNT = int(os.getenv("INITIAL_PUSH_COUNT", "0"))
DRY_RUN = os.getenv("DRY_RUN", "false").lower() in ("1", "true", "yes")

BEIJING_TZ = timezone(timedelta(hours=8))

# 内嵌 FC INFORMATION 官方绿色图标（若本地存在 assets/fc_info_logo.png 则优先读取本地文件）
DEFAULT_LOGO_B64 = (
    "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"
    "AAAAAElFTkSuQmCC"
)


def get_logo_data_uri() -> str:
    if LOGO_PATH.is_file():
        b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
        ext = LOGO_PATH.suffix.lower().lstrip(".") or "png"
        mime = "jpeg" if ext in ("jpg", "jpeg") else ext
        return f"data:image/{mime};base64,{b64}"
    return f"data:image/png;base64,{DEFAULT_LOGO_B64}"


def now_beijing() -> datetime:
    return datetime.now(BEIJING_TZ)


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


def compute_fingerprint(player_id: str, chip_texts: list[str]) -> str:
    normalized = [re.sub(r"\s+", " ", t.strip()) for t in chip_texts if t.strip()]
    payload = f"{player_id}|{'||'.join(sorted(normalized))}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


# ==============================================================================
# Playwright 抓取 FUT.GG Upgrade Hub（卡面截图 + 原生官方 SVG/IMG 提取）
# ==============================================================================
EXTRACT_CARDS_JS = r"""
async (maxCards) => {
  // 辅助函数：将远程或相对图片转成 data URI，保证离线渲染不丢图
  async function imgToDataUrl(img) {
    try {
      const src = img.currentSrc || img.src || '';
      if (!src) return '';
      if (src.startsWith('data:')) return src;
      const resp = await fetch(src, { credentials: 'omit' });
      if (!resp.ok) return src;
      const blob = await resp.blob();
      return await new Promise((resolve) => {
        const reader = new FileReader();
        reader.onloadend = () => resolve(reader.result || src);
        reader.onerror = () => resolve(src);
        reader.readAsDataURL(blob);
      });
    } catch {
      return img.currentSrc || img.src || '';
    }
  }

  // 查找所有包含「比较 / Compare」按钮或双卡对比结构的升级卡片容器
  const candidates = [];
  const seenNodes = new Set();

  // 策略 1：以包含 /compare/ 或 比较 按钮的祖先卡片块定位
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
    if (candidates.length >= maxCards) break;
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
      if (candidates.length >= maxCards) break;
    }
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

    // 给右侧升级卡容器打上唯一标记，供 Python 侧精准 element.screenshot()
    let shotTarget = afterLink;
    if (
      afterLink.parentElement &&
      afterLink.parentElement.querySelectorAll('a[href*="/players/"]').length === 1
    ) {
      shotTarget = afterLink.parentElement;
    }
    const shotAttr = `fc-upgrade-card-${idx}`;
    shotTarget.setAttribute('data-fc-shot', shotAttr);

    // 提取球员名：优先取卡面 img 的 alt，最后回退到 URL slug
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

    // 提取底部的增量变化胶囊（排除「比较」按钮、「新」角标以及卡面内部文字）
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
      const hasIcon = Boolean(el.querySelector('svg, img'));
      const looksLikeDelta = /^[+\-]\d+/.test(txt) || txt.includes('→') || txt.includes('->') || hasIcon;
      return hasBorderOrBg && looksLikeDelta;
    });

    for (const el of possibleChips) {
      const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!txt || chipSeen.has(txt)) continue;

      const containsOther = possibleChips.some((other) => other !== el && el.contains(other));
      if (containsOther) continue;

      chipSeen.add(txt);

      let svgHtml = '';
      let imgSrc = '';
      let isGoldIcon = false;

      const svg = el.querySelector('svg');
      const img = el.querySelector('img');
      if (svg) {
        const clone = svg.cloneNode(true);
        clone.removeAttribute('class');
        clone.setAttribute('width', '17');
        clone.setAttribute('height', '17');
        svgHtml = clone.outerHTML;
        const rawSvg = svg.outerHTML.toLowerCase();
        const cls = (el.className || '').toString().toLowerCase() + ' ' + (svg.getAttribute('class') || '').toLowerCase();
        if (
          rawSvg.includes('#eab308') ||
          rawSvg.includes('#facc15') ||
          rawSvg.includes('#f59e0b') ||
          rawSvg.includes('#ffd700') ||
          rawSvg.includes('gold') ||
          cls.includes('plus') ||
          cls.includes('gold') ||
          cls.includes('yellow') ||
          txt.endsWith('+')
        ) {
          isGoldIcon = true;
        }
      } else if (img) {
        imgSrc = await imgToDataUrl(img);
        const rawImg = ((img.src || '') + ' ' + (img.alt || '') + ' ' + (img.className || '')).toLowerCase();
        if (rawImg.includes('plus') || rawImg.includes('gold') || txt.endsWith('+')) {
          isGoldIcon = true;
        }
      }

      chips.push({
        text: txt,
        svg_html: svgHtml,
        img_src: imgSrc,
        is_gold: isGoldIcon,
      });
    }

    if (chips.length === 0) continue;

    results.push({
      player_id: playerId,
      player_name: playerName,
      player_url: href.startsWith('http') ? href : `https://www.fut.gg${href}`,
      shot_attr: shotAttr,
      chips,
    });
  }

  return results;
}
"""


def classify_chip(chip: dict[str, Any]) -> str:
    """将提取到的增量胶囊归类到 V4 对应的视觉样式类。"""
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
    if chip.get("is_gold") or text.endswith("+") or "++" in text:
        if re.search(r"(ST|LW|RW|LM|RM|CAM|CM|CDM|LB|RB|CB|GK)", upper):
            return "role"
        return "ps_plus"
    if chip.get("svg_html") or chip.get("img_src"):
        return "ps"
    return "stat"


def scrape_upgrade_hub(page: Page) -> list[dict[str, Any]]:
    print(f"[INFO] 正在访问 {UPGRADE_HUB_URL} ...")
    page.goto(UPGRADE_HUB_URL, wait_until="domcontentloaded", timeout=60_000)

    try:
        page.wait_for_selector('a[href*="/players/"]', timeout=30_000)
    except Exception:
        print("[WARN] 等待球员链接超时，尝试继续解析当前 DOM", file=sys.stderr)

    page.evaluate("window.scrollTo(0, 600)")
    page.wait_for_timeout(1200)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(800)

    raw_cards: list[dict[str, Any]] = page.evaluate(EXTRACT_CARDS_JS, MAX_CARDS_TO_SCAN)
    print(f"[INFO] 页面共解析到 {len(raw_cards)} 条升级记录")

    enriched: list[dict[str, Any]] = []
    for item in raw_cards:
        for chip in item["chips"]:
            chip["kind"] = classify_chip(chip)

        chip_texts = [c["text"] for c in item["chips"]]
        item["fingerprint"] = compute_fingerprint(item["player_id"], chip_texts)
        enriched.append(item)

    return enriched


def capture_card_screenshots(page: Page, items: list[dict[str, Any]]) -> None:
    """只对真正需要推送的新增球员截取右侧升级后卡面，节省耗时。"""
    for item in items:
        shot_attr = item["shot_attr"]
        locator = page.locator(f'[data-fc-shot="{shot_attr}"]').first
        try:
            locator.scroll_into_view_if_needed(timeout=5_000)
            page.wait_for_timeout(150)
            png_bytes = locator.screenshot(type="png")
            b64 = base64.b64encode(png_bytes).decode("ascii")
            item["card_img_data_uri"] = f"data:image/png;base64,{b64}"
        except Exception as exc:
            print(f"[WARN] 截取卡面失败 ({item['player_name']}): {exc}", file=sys.stderr)
            item["card_img_data_uri"] = ""


# ==============================================================================
# V4 风格 HTML 生成与 Playwright 高清出图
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
  padding: 28px 34px 26px;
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
  gap: 20px;
}

.header-left h1 {
  font-size: 34px;
  font-weight: 900;
  letter-spacing: -0.01em;
  line-height: 1.2;
  color: #ffffff;
  margin-bottom: 14px;
}

.pills-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.pill-date {
  display: inline-flex;
  align-items: center;
  padding: 6px 14px;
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
  padding: 6px 14px;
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
  gap: 8px;
  flex-shrink: 0;
}

.brand-logo-img {
  width: 58px;
  height: 58px;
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

.canvas-body {
  padding: 22px 34px 26px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 单个球员卡片：白底圆角 + 严格上对齐（无左侧绿条、无分类小标题、无“新”标签） */
.upgrade-row {
  background: var(--card-bg);
  border: 1px solid var(--card-border);
  border-radius: 14px;
  padding: 16px 18px;
  display: grid;
  grid-template-columns: 148px 1fr;
  gap: 18px;
  align-items: start;
}

.card-art-slot {
  background: #181a24;
  border-radius: 10px;
  padding: 6px;
  border: 1px solid #2a2e3f;
}

.card-art-slot img {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 6px;
}

.delta-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 2px;
  min-width: 0;
}

.delta-player-name {
  font-size: 21px;
  font-weight: 900;
  color: var(--ink);
  line-height: 1.2;
  letter-spacing: -0.01em;
  padding-bottom: 10px;
  border-bottom: 1px solid #edf0ef;
}

.chips-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 11px;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 700;
  line-height: 1.2;
  font-family: "JetBrains Mono", "Noto Sans CJK SC", "Noto Sans SC", sans-serif;
}

.chip svg,
.chip img {
  width: 17px;
  height: 17px;
  flex-shrink: 0;
  object-fit: contain;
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
  font-size: 12.5px;
  padding: 6px 9px;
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

.chip-role {
  background: #eef2ff;
  color: #3730a3;
  border: 1px solid #c7d2fe;
}

.canvas-footer {
  background: #ffffff;
  border-top: 1px solid #e5e7eb;
  padding: 15px 34px;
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
    if chip.get("svg_html"):
        icon_html = chip["svg_html"]
    elif chip.get("img_src"):
        icon_html = f'<img src="{html.escape(chip["img_src"])}" alt="">'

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
        return f'<span class="chip chip-ps-plus">{icon_html}{safe_text}</span>'
    if kind == "ps":
        return f'<span class="chip chip-ps">{icon_html}{safe_text}</span>'
    if kind == "score":
        return f'<span class="chip chip-score">{icon_html}{safe_text}</span>'
    if kind == "rarity":
        return f'<span class="chip chip-rarity">{icon_html}{safe_text}</span>'
    return f'<span class="chip chip-role">{icon_html}{safe_text}</span>'


def build_page_html(
    players: list[dict[str, Any]],
    total_count: int,
    date_str: str,
    page_idx: int,
    total_pages: int,
    logo_uri: str,
) -> str:
    rows_html: list[str] = []
    for p in players:
        chips_html = "".join(render_chip_html(c) for c in p["chips"])
        img_tag = (
            f'<img src="{p["card_img_data_uri"]}" alt="{html.escape(p["player_name"])}">'
            if p.get("card_img_data_uri")
            else f'<div style="color:#9ca3af;font-size:12px;text-align:center;padding:48px 8px;">{html.escape(p["player_name"])}</div>'
        )
        rows_html.append(
            f"""
            <div class="upgrade-row">
              <div class="card-art-slot">{img_tag}</div>
              <div class="delta-panel">
                <div class="delta-player-name">{html.escape(p["player_name"])}</div>
                <div class="chips-wrap">{chips_html}</div>
              </div>
            </div>
            """
        )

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
    <div class="canvas-body">
      {"".join(rows_html)}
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
        render_page.wait_for_timeout(200)
        out_path = OUTPUT_DIR / f"fc_upgrade_{date_str.replace('/', '')}_p{idx + 1}.png"
        render_page.locator("#capture-root").screenshot(path=str(out_path), type="png")
        png_paths.append(out_path)
        print(f"[INFO] 已渲染卡片图片: {out_path}")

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
        page = context.new_page()

        try:
            cards = scrape_upgrade_hub(page)
            if not cards:
                print("[WARN] 本次未抓取到任何升级记录，跳过更新快照与推送")
                return 0

            if FORCE_TEST_COUNT > 0:
                print(f"[INFO] 测试模式：强制选取最新 {FORCE_TEST_COUNT} 名球员出图")
                to_push = cards[:FORCE_TEST_COUNT]
            elif is_first_run:
                print(f"[INFO] 首次初始化快照，共记录 {len(cards)} 条基线数据")
                to_push = cards[:INITIAL_PUSH_COUNT] if INITIAL_PUSH_COUNT > 0 else []
            else:
                to_push = [c for c in cards if c["fingerprint"] not in seen]

            if to_push:
                print(f"[INFO] 检测到 {len(to_push)} 名新增升级球员，开始截取卡面并渲染 V4 卡片...")
                capture_card_screenshots(page, to_push)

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
                for c in cards:
                    fp = c["fingerprint"]
                    if fp not in seen:
                        seen[fp] = {
                            "player_id": c["player_id"],
                            "player_name": c["player_name"],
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