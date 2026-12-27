import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { THEME } from "../theme";
import { CanvasFormat, ProcessFlowData } from "../types";

interface Props {
  data: ProcessFlowData;
  canvasFormat: CanvasFormat;
}

export const ProcessFlow: React.FC<Props> = ({ data, canvasFormat }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const isPortrait = canvasFormat === "portrait";

  const nodes = Array.isArray(data?.nodes) ? data.nodes.slice(0, 4) : [];

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: isPortrait ? 16 : 36,
        backgroundColor: THEME.surface,
        border: `1px solid ${THEME.grid}`,
        borderRadius: 10,
        padding: isPortrait ? "24px 24px" : "48px 56px",
      }}
    >
      <div>
        <div
          style={{
            fontFamily: THEME.fontMono,
            fontSize: isPortrait ? 18 : 20,
            color: THEME.cyan,
            letterSpacing: "0.14em",
            textTransform: "uppercase",
            marginBottom: 8,
          }}
        >
          MECHANISM SEQUENCE
        </div>
        <div
          style={{
            fontSize: isPortrait ? 38 : 44,
            fontWeight: 700,
            color: THEME.ink,
          }}
        >
          {data?.title || "System Process"}
        </div>
        {data?.subtitle ? (
          <div style={{ marginTop: 8, fontSize: 22, color: THEME.muted }}>
            {data.subtitle}
          </div>
        ) : null}
      </div>

      <div
        style={{
          display: "flex",
          flexDirection: isPortrait ? "column" : "row",
          alignItems: "center",
          justifyContent: "space-between",
          gap: isPortrait ? 12 : 16,
        }}
      >
        {nodes.map((node, idx) => {
          const stepStart = Math.round(idx * durationInFrames * 0.12);
          const stepEnd = Math.max(stepStart + 10, stepStart + 16);
          const nodeOpacity = interpolate(frame, [stepStart, stepEnd], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.out(Easing.cubic),
          });
          const arrowProgress = interpolate(
            frame,
            [stepStart + 6, stepStart + 20],
            [0, 1],
            {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: Easing.out(Easing.cubic),
            }
          );

          const accentColor = node.accent ? THEME.amber : THEME.cyan;

          return (
            <React.Fragment key={idx}>
              <div
                style={{
                  flex: isPortrait ? "none" : 1,
                  width: isPortrait ? "100%" : "auto",
                  backgroundColor: THEME.bg,
                  border: `1.5px solid ${node.accent ? THEME.amber : THEME.grid}`,
                  borderTop: `4px solid ${accentColor}`,
                  borderRadius: 8,
                  padding: isPortrait ? "14px 18px" : "28px 24px",
                  opacity: nodeOpacity,
                  display: "flex",
                  flexDirection: "column",
                  gap: isPortrait ? 4 : 8,
                }}
              >
                <div
                  style={{
                    fontFamily: THEME.fontMono,
                    fontSize: 16,
                    color: accentColor,
                    letterSpacing: "0.1em",
                  }}
                >
                  STEP 0{idx + 1}
                </div>
                <div
                  style={{
                    fontSize: isPortrait ? 26 : 26,
                    fontWeight: 700,
                    color: THEME.ink,
                    lineHeight: 1.25,
                  }}
                >
                  {node.title}
                </div>
                {node.sublabel ? (
                  <div
                    style={{
                      fontSize: isPortrait ? 19 : 19,
                      color: THEME.muted,
                      lineHeight: 1.35,
                    }}
                  >
                    {node.sublabel}
                  </div>
                ) : null}
              </div>

              {idx < nodes.length - 1 ? (
                isPortrait ? (
                  <svg width="32" height="28" viewBox="0 0 36 44">
                    <line
                      x1="18"
                      y1="2"
                      x2="18"
                      y2="36"
                      stroke={THEME.cyan}
                      strokeWidth="3"
                      strokeDasharray="40"
                      strokeDashoffset={40 * (1 - arrowProgress)}
                    />
                    <polyline
                      points="10,28 18,38 26,28"
                      fill="none"
                      stroke={THEME.cyan}
                      strokeWidth="3"
                      opacity={arrowProgress > 0.7 ? 1 : 0}
                    />
                  </svg>
                ) : (
                  <svg width="56" height="36" viewBox="0 0 56 36" style={{ flexShrink: 0 }}>
                    <line
                      x1="4"
                      y1="18"
                      x2="48"
                      y2="18"
                      stroke={THEME.cyan}
                      strokeWidth="3"
                      strokeDasharray="50"
                      strokeDashoffset={50 * (1 - arrowProgress)}
                    />
                    <polyline
                      points="38,9 49,18 38,27"
                      fill="none"
                      stroke={THEME.cyan}
                      strokeWidth="3"
                      opacity={arrowProgress > 0.7 ? 1 : 0}
                    />
                  </svg>
                )
              ) : null}
            </React.Fragment>
          );
        })}
      </div>
    </div>
  );
};
