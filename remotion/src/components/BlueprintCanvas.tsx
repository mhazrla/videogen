import React from "react";
import { AbsoluteFill } from "remotion";
import { CanvasFormat } from "../types";

export const THEME = {
  bg: "#0B1220",
  surface: "#111827",
  grid: "#1E293B",
  ink: "#E2E8F0",
  muted: "#94A3B8",
  amber: "#F59E0B",
  cyan: "#38BDF8",
  fontSans: '"Inter", "Segoe UI", system-ui, -apple-system, sans-serif',
  fontMono: '"JetBrains Mono", "Cascadia Mono", "Consolas", monospace',
} as const;

export interface SafeArea {
  top: number;
  right: number;
  bottom: number;
  left: number;
}

export function getSafeArea(canvasFormat: CanvasFormat): SafeArea {
  if (canvasFormat === "portrait") {
    // YouTube Shorts Safe Zone: 15% top (288px) to 68% bottom (1306px -> bottom 614px)
    // Leaves 70%-92% open for burn-in subtitles and bottom UI chrome, right 15% clear.
    return { top: 288, right: 165, bottom: 614, left: 72 };
  }
  return { top: 72, right: 96, bottom: 84, left: 96 };
}

interface BlueprintCanvasProps {
  canvasFormat: CanvasFormat;
  children: React.ReactNode;
}

export const BlueprintCanvas: React.FC<BlueprintCanvasProps> = ({
  canvasFormat,
  children,
}) => {
  const width = canvasFormat === "portrait" ? 1080 : 1920;
  const height = canvasFormat === "portrait" ? 1920 : 1080;
  const safe = getSafeArea(canvasFormat);

  const corners: Array<{ x: number; y: number }> = [
    { x: safe.left, y: safe.top },
    { x: width - safe.right, y: safe.top },
    { x: safe.left, y: height - safe.bottom },
    { x: width - safe.right, y: height - safe.bottom },
  ];

  return (
    <AbsoluteFill
      style={{
        backgroundColor: THEME.bg,
        color: THEME.ink,
        fontFamily: THEME.fontSans,
        overflow: "hidden",
      }}
    >
      {/* Subtle technical engineering grid */}
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        style={{
          position: "absolute",
          inset: 0,
          pointerEvents: "none",
        }}
      >
        <defs>
          <pattern
            id="minorGrid"
            width="48"
            height="48"
            patternUnits="userSpaceOnUse"
          >
            <path
              d="M 48 0 L 0 0 0 48"
              fill="none"
              stroke={THEME.grid}
              strokeWidth="1"
              strokeOpacity="0.45"
            />
          </pattern>
          <pattern
            id="majorGrid"
            width="192"
            height="192"
            patternUnits="userSpaceOnUse"
          >
            <rect width="192" height="192" fill="url(#minorGrid)" />
            <path
              d="M 192 0 L 0 0 0 192"
              fill="none"
              stroke={THEME.grid}
              strokeWidth="1.5"
              strokeOpacity="0.85"
            />
          </pattern>
        </defs>
        <rect width={width} height={height} fill="url(#majorGrid)" />

        {/* Safe-area corner crosshairs */}
        {corners.map((pt, idx) => (
          <g key={idx} opacity={0.7}>
            <line
              x1={pt.x - 10}
              y1={pt.y}
              x2={pt.x + 10}
              y2={pt.y}
              stroke={THEME.muted}
              strokeWidth="1.5"
            />
            <line
              x1={pt.x}
              y1={pt.y - 10}
              x2={pt.x}
              y2={pt.y + 10}
              stroke={THEME.muted}
              strokeWidth="1.5"
            />
          </g>
        ))}
      </svg>

      {/* Safe-area content container */}
      <div
        style={{
          position: "absolute",
          top: safe.top,
          right: safe.right,
          bottom: safe.bottom,
          left: safe.left,
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
        }}
      >
        {children}
      </div>
    </AbsoluteFill>
  );
};
