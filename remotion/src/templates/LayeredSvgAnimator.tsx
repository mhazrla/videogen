import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, LayeredSvgData, SvgEasingKind } from "../types";

interface Props {
  data: LayeredSvgData;
  canvasFormat: CanvasFormat;
}

function resolveEasing(kind?: SvgEasingKind) {
  if (kind === "linear") {
    return (t: number) => t;
  }
  if (kind === "cubicInOut") {
    return Easing.inOut(Easing.cubic);
  }
  return Easing.out(Easing.cubic);
}

interface TargetState {
  translateX?: number;
  translateY?: number;
  rotate?: number;
  scale?: number;
  opacity?: number;
  strokeDraw?: number;
  clipRevealUp?: number;
  originX?: number;
  originY?: number;
}

function unwrapRawSvgTransforms(svgMarkup: string, targetIds: Set<string>): string {
  if (!svgMarkup || targetIds.size === 0) return svgMarkup;
  let out = svgMarkup;
  for (const rawId of targetIds) {
    const safeId = rawId.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const openRe = new RegExp(`<g\\b([^>]*\\bid=["']${safeId}["'][^>]*)>`, "i");
    const m = openRe.exec(out);
    if (!m) continue;
    const attrs = m[1];
    const tfMatch = /\btransform=["']([^"']+)["']/i.exec(attrs);
    const cleanedAttrs = attrs
      .replace(/\s*\btransform=["'][^"']+["']/gi, "")
      .replace(/\s*\boriginX=["'][^"']+["']/gi, "")
      .replace(/\s*\boriginY=["'][^"']+["']/gi, "");
    if (!tfMatch) {
      if (cleanedAttrs !== attrs) {
        out = out.slice(0, m.index) + `<g${cleanedAttrs}>` + out.slice(m.index + m[0].length);
      }
      continue;
    }
    const tfVal = tfMatch[1];
    // Find matching closing </g> by tracking <g ...> / </g> nesting depth
    let idx = m.index + m[0].length;
    let depth = 1;
    const tagRe = /<\/?g\b[^>]*>/gi;
    tagRe.lastIndex = idx;
    let closeEnd = -1;
    let tm: RegExpExecArray | null;
    while ((tm = tagRe.exec(out)) !== null) {
      const tok = tm[0];
      if (tok.startsWith("</")) {
        depth -= 1;
        if (depth === 0) {
          closeEnd = tm.index + tok.length;
          break;
        }
      } else if (!tok.endsWith("/>")) {
        depth += 1;
      }
    }
    if (closeEnd > m.index) {
      const innerBody = out.slice(m.index + m[0].length, closeEnd - "</g>".length);
      const wrapped = `<g transform="${tfVal}"><g${cleanedAttrs}>${innerBody}</g></g>`;
      out = out.slice(0, m.index) + wrapped + out.slice(closeEnd);
    }
  }
  return out;
}

export const LayeredSvgAnimator: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const tracks = Array.isArray(data?.tracks) ? data.tracks : [];
  const lastFrame = Math.max(1, durationInFrames - 1);

  const byTarget = new Map<string, TargetState>();

  for (const track of tracks) {
    if (!track || !track.targetId) continue;
    const startPct = Math.max(0, Math.min(1, track.startPct ?? 0));
    const endPct = Math.max(startPct + 0.001, Math.min(1, track.endPct ?? 1));
    const fStart = startPct * lastFrame;
    const fEnd = Math.max(fStart + 0.01, endPct * lastFrame);

    const val = interpolate(frame, [fStart, fEnd], [track.from, track.to], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: resolveEasing(track.easing),
    });

    const prev = byTarget.get(track.targetId) || {};
    if (typeof track.originX === "number" && Number.isFinite(track.originX)) {
      prev.originX = track.originX;
    }
    if (typeof track.originY === "number" && Number.isFinite(track.originY)) {
      prev.originY = track.originY;
    }
    switch (track.property) {
      case "translateX":
        prev.translateX = val;
        break;
      case "translateY":
        prev.translateY = val;
        break;
      case "rotate":
        prev.rotate = val;
        break;
      case "scale":
        prev.scale = val;
        break;
      case "opacity":
        prev.opacity = val;
        break;
      case "strokeDraw":
        prev.strokeDraw = val;
        break;
      case "clipRevealUp":
        prev.clipRevealUp = val;
        break;
    }
    byTarget.set(track.targetId, prev);
  }

  const targetIds = new Set<string>(Array.from(byTarget.keys()));
  const sanitizedSvg = unwrapRawSvgTransforms(data?.svgMarkup || "", targetIds);

  const cssRules: string[] = [
    ".videogen-svg-host svg { width: 100%; height: 100%; display: block; }",
  ];

  byTarget.forEach((st, targetId) => {
    const safeId = targetId.replace(/[^A-Za-z0-9_-]/g, "");
    if (!safeId) return;

    const hasExplicitOrigin =
      typeof st.originX === "number" &&
      Number.isFinite(st.originX) &&
      typeof st.originY === "number" &&
      Number.isFinite(st.originY);
    const props: string[] = hasExplicitOrigin
      ? [
          "transform-box: view-box !important;",
          `transform-origin: ${st.originX!.toFixed(2)}px ${st.originY!.toFixed(2)}px !important;`,
        ]
      : [
          "transform-box: fill-box !important;",
          "transform-origin: 50% 50% !important;",
        ];

    const transforms: string[] = [];
    if (st.translateX !== undefined) {
      transforms.push(`translateX(${st.translateX.toFixed(3)}px)`);
    }
    if (st.translateY !== undefined) {
      transforms.push(`translateY(${st.translateY.toFixed(3)}px)`);
    }
    if (st.rotate !== undefined) {
      transforms.push(`rotate(${st.rotate.toFixed(3)}deg)`);
    }
    if (st.scale !== undefined) {
      transforms.push(`scale(${st.scale.toFixed(4)})`);
    }
    if (transforms.length > 0) {
      props.push(`transform: ${transforms.join(" ")};`);
    }
    if (st.opacity !== undefined) {
      props.push(`opacity: ${Math.max(0, Math.min(1, st.opacity)).toFixed(4)};`);
    }
    if (st.strokeDraw !== undefined) {
      const clamped = Math.max(0, Math.min(1, st.strokeDraw));
      props.push("stroke-dasharray: 1000;");
      props.push(`stroke-dashoffset: ${((1 - clamped) * 1000).toFixed(2)};`);
    }
    if (st.clipRevealUp !== undefined) {
      const clamped = Math.max(0, Math.min(1, st.clipRevealUp));
      props.push(`clip-path: inset(${((1 - clamped) * 100).toFixed(2)}% 0 0 0);`);
    }

    cssRules.push(`.videogen-svg-host svg #${safeId}, #${safeId} { ${props.join(" ")} }`);
  });

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: isPortrait ? 14 : 18,
        width: "100%",
        height: "100%",
        justifyContent: isPortrait ? "flex-start" : "space-between",
        paddingTop: isPortrait ? 60 : 10,
        paddingBottom: isPortrait ? 430 : 20,
      }}
    >
      <style dangerouslySetInnerHTML={{ __html: cssRules.join("\n") }} />

      {data?.title ? (
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "baseline",
            gap: 16,
            maxHeight: isPortrait ? "12%" : "14%",
            overflow: "hidden",
            flexShrink: 0,
          }}
        >
          <div
            style={{
              fontSize: isPortrait ? 34 : 38,
              fontWeight: 700,
              color: THEME.ink,
            }}
          >
            {data.title}
          </div>
          <div
            style={{
              fontFamily: THEME.fontMono,
              fontSize: 16,
              color: THEME.cyan,
              letterSpacing: "0.12em",
              textTransform: "uppercase",
              whiteSpace: "nowrap",
            }}
          >
            SCHEMATIC
          </div>
        </div>
      ) : null}

      <div
        className="videogen-svg-host"
        style={{
          flex: 1,
          width: "100%",
          minHeight: isPortrait ? 620 : 0,
          backgroundColor: THEME.surface,
          border: `1px solid ${THEME.grid}`,
          borderRadius: 10,
          padding: isPortrait ? 16 : 28,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
        }}
        dangerouslySetInnerHTML={{ __html: sanitizedSvg }}
      />

      {data?.caption ? (
        <div
          style={{
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 18 : 20,
            color: THEME.muted,
            letterSpacing: "0.04em",
          }}
        >
          {data.caption}
        </div>
      ) : null}
    </div>
  );
};
