import React from "react";
import {
  AbsoluteFill,
  Easing,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { THEME } from "../styles/theme";

export interface CalloutItem {
  x: number;
  y: number;
  label: string;
  dx?: number;
  dy?: number;
}

export interface DimensionLine {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  label: string;
}

export interface LoupeSpec {
  x: number;
  y: number;
  targetX?: number;
  targetY?: number;
  zoom?: number;
  radius?: number;
  label?: string;
}

export interface AnnotatedMediaData {
  title?: string;
  mediaSrc: string;
  callouts?: CalloutItem[];
  dimensionLines?: DimensionLine[];
  loupe?: LoupeSpec;
  caption?: string;
}

interface Props {
  data: AnnotatedMediaData;
  canvasFormat?: "landscape" | "portrait";
}

function resolveMediaUrl(src: string): string {
  const s = (src || "").trim();
  if (!s) return "";
  if (
    s.startsWith("http://") ||
    s.startsWith("https://") ||
    s.startsWith("data:") ||
    s.startsWith("file://")
  ) {
    return s;
  }
  return staticFile(s.replace(/^\/+/, ""));
}

function cleanTelemetryText(raw: string | undefined): string {
  if (!raw) return "";
  return raw
    .replace(/\uFFFD/g, "")
    .replace(/\$/g, "")
    .replace(/\\propto/g, "∝")
    .trim();
}

export const AnnotatedMedia: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";
  const mediaUrl = resolveMediaUrl(data?.mediaSrc || "");

  const titleText = cleanTelemetryText(data?.title) || "ENGINEERING TELEMETRY";
  const captionText = cleanTelemetryText(data?.caption);
  const callouts = (Array.isArray(data?.callouts) ? data.callouts : [])
    .slice(0, 3)
    .map((c) => cleanTelemetryText(c?.label))
    .filter(Boolean);
  const dimLines = (Array.isArray(data?.dimensionLines) ? data.dimensionLines : [])
    .slice(0, 2)
    .map((d) => cleanTelemetryText(d?.label))
    .filter(Boolean);
  const loupeLabel = cleanTelemetryText(data?.loupe?.label);

  const telemetryItems: Array<{ tag: string; label: string; accent: "amber" | "cyan" }> = [];
  callouts.forEach((lbl, i) => {
    telemetryItems.push({
      tag: `SPEC 0${i + 1}`,
      label: lbl,
      accent: i === 0 ? "amber" : "cyan",
    });
  });
  if (loupeLabel && telemetryItems.length < 4) {
    telemetryItems.push({
      tag: "FOCUS",
      label: loupeLabel,
      accent: "amber",
    });
  }

  const totalFrames = Math.max(1, durationInFrames);
  const bgScale = interpolate(frame, [0, totalFrames], [1.0, 1.07], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.quad),
  });

  const headerIn = spring({
    frame,
    fps,
    config: { damping: 24, stiffness: 130 },
  });

  const bracketDraw = interpolate(frame, [0, 18], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  const padX = isPortrait ? 36 : 52;
  const topY = isPortrait ? 44 : 34;
  const bottomY = isPortrait ? 180 : 38;
  const bracketSize = isPortrait ? 26 : 34;

  return (
    <AbsoluteFill style={{ backgroundColor: THEME.bg, overflow: "hidden" }}>
      {mediaUrl ? (
        <Img
          src={mediaUrl}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            objectPosition: "center center",
            transform: `scale(${bgScale.toFixed(4)})`,
            filter: "brightness(0.84) contrast(1.08) saturate(0.92)",
          }}
        />
      ) : null}

      {/* Editorial vignette & side gradient for clean telemetry legibility */}
      <AbsoluteFill
        style={{
          background: isPortrait
            ? "linear-gradient(180deg, rgba(11,18,32,0.78) 0%, rgba(11,18,32,0.16) 34%, rgba(11,18,32,0.45) 68%, rgba(11,18,32,0.88) 100%)"
            : "linear-gradient(90deg, rgba(11,18,32,0.35) 0%, rgba(11,18,32,0.12) 48%, rgba(11,18,32,0.82) 100%)",
        }}
      />

      {/* Subtle corner HUD brackets */}
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        style={{ position: "absolute", inset: 0, pointerEvents: "none", zIndex: 10 }}
      >
        <g stroke={THEME.cyan} strokeWidth={2.5} fill="none" opacity={bracketDraw * 0.72}>
          <polyline points={`${padX},${topY + bracketSize} ${padX},${topY} ${padX + bracketSize},${topY}`} />
          <polyline points={`${width - padX - bracketSize},${topY} ${width - padX},${topY} ${width - padX},${topY + bracketSize}`} />
          <polyline points={`${padX},${height - bottomY - bracketSize} ${padX},${height - bottomY} ${padX + bracketSize},${height - bottomY}`} />
          <polyline points={`${width - padX - bracketSize},${height - bottomY} ${width - padX},${height - bottomY} ${width - padX},${height - bottomY - bracketSize}`} />
        </g>
      </svg>

      {/* Top CAD Header */}
      <div
        style={{
          position: "absolute",
          top: topY + 10,
          left: padX + 14,
          right: padX + 14,
          zIndex: 20,
          display: "flex",
          alignItems: "center",
          gap: 12,
          opacity: headerIn,
          transform: `translateY(${((1 - headerIn) * -12).toFixed(1)}px)`,
        }}
      >
        <div
          style={{
            padding: "5px 10px",
            backgroundColor: THEME.amber,
            color: THEME.bg,
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 14 : 15,
            fontWeight: 800,
            letterSpacing: "0.08em",
            borderRadius: 4,
          }}
        >
          CAD HUD
        </div>
        <div
          style={{
            padding: "7px 14px",
            backgroundColor: "rgba(11,18,32,0.88)",
            border: `1px solid ${THEME.line}`,
            borderRadius: 5,
            color: THEME.ink,
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 18 : 21,
            fontWeight: 700,
            letterSpacing: "0.04em",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {titleText}
        </div>
      </div>

      {/* Telemetry Readout Cards */}
      {telemetryItems.length > 0 ? (
        <div
          style={{
            position: "absolute",
            ...(isPortrait
              ? {
                  top: topY + 76,
                  left: padX + 14,
                  right: padX + 14,
                  flexDirection: "column",
                  gap: 8,
                }
              : {
                  top: topY + 86,
                  right: padX + 14,
                  width: Math.min(430, Math.round(width * 0.27)),
                  flexDirection: "column",
                  gap: 12,
                }),
            zIndex: 25,
            display: "flex",
          }}
        >
          {telemetryItems.map((item, idx) => {
            const p = spring({
              frame: Math.max(0, frame - (6 + idx * 6)),
              fps,
              config: { damping: 22, stiffness: 140 },
            });
            const accentColor = item.accent === "amber" ? THEME.amber : THEME.cyan;
            return (
              <div
                key={`${item.tag}-${idx}`}
                style={{
                  opacity: p,
                  transform: `translateX(${((1 - p) * 28).toFixed(1)}px)`,
                  backgroundColor: "rgba(11,18,32,0.90)",
                  borderLeft: `4px solid ${accentColor}`,
                  borderTop: `1px solid rgba(148,163,184,0.28)`,
                  borderRight: `1px solid rgba(148,163,184,0.28)`,
                  borderBottom: `1px solid rgba(148,163,184,0.28)`,
                  borderRadius: 6,
                  padding: isPortrait ? "9px 14px" : "12px 16px",
                  boxShadow: "0 8px 24px rgba(0,0,0,0.45)",
                }}
              >
                <div
                  style={{
                    fontFamily: THEME.fontMono,
                    fontSize: isPortrait ? 12 : 13,
                    fontWeight: 700,
                    color: accentColor,
                    letterSpacing: "0.08em",
                    marginBottom: 2,
                  }}
                >
                  {item.tag}
                </div>
                <div
                  style={{
                    fontFamily: THEME.fontMono,
                    fontSize: isPortrait ? 18 : 21,
                    fontWeight: 700,
                    color: THEME.ink,
                    lineHeight: 1.2,
                  }}
                >
                  {item.label}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      {/* Bottom Spec Strip (dimensionLines + caption) */}
      {dimLines.length > 0 || captionText ? (
        <div
          style={{
            position: "absolute",
            bottom: bottomY + 12,
            left: padX + 14,
            right: padX + 14,
            zIndex: 25,
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            gap: 10,
            opacity: headerIn,
          }}
        >
          {dimLines.map((lbl, idx) => (
            <div
              key={`dim-${idx}`}
              style={{
                padding: "7px 14px",
                backgroundColor: "rgba(11,18,32,0.92)",
                border: `1.5px solid ${THEME.cyan}`,
                borderRadius: 5,
                color: THEME.cyan,
                fontFamily: THEME.fontMono,
                fontSize: isPortrait ? 16 : 19,
                fontWeight: 700,
                whiteSpace: "nowrap",
              }}
            >
              {lbl}
            </div>
          ))}
          {captionText ? (
            <div
              style={{
                padding: "7px 14px",
                backgroundColor: "rgba(11,18,32,0.84)",
                border: `1px solid ${THEME.line}`,
                borderRadius: 5,
                color: THEME.muted,
                fontFamily: THEME.fontSans,
                fontSize: isPortrait ? 15 : 17,
                fontWeight: 500,
              }}
            >
              {captionText}
            </div>
          ) : null}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
