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

  const cssRules: string[] = [
    ".videogen-svg-host svg { width: 100%; height: 100%; display: block; }",
  ];

  byTarget.forEach((st, targetId) => {
    const safeId = targetId.replace(/[^A-Za-z0-9_-]/g, "");
    if (!safeId) return;

    const props: string[] = [
      "transform-box: fill-box;",
      "transform-origin: center;",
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

    cssRules.push(`#${safeId} { ${props.join(" ")} }`);
  });

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: isPortrait ? 20 : 22,
        height: "100%",
        justifyContent: "center",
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
          minHeight: 0,
          backgroundColor: THEME.surface,
          border: `1px solid ${THEME.grid}`,
          borderRadius: 10,
          padding: isPortrait ? 24 : 32,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          overflow: "hidden",
        }}
        dangerouslySetInnerHTML={{ __html: data?.svgMarkup || "" }}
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
