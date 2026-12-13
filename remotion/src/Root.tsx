import React from "react";
import { Composition } from "remotion";
import { SceneRouter } from "./SceneRouter";
import { MotionDiagramProps } from "./types";

const DEFAULT_PROPS: MotionDiagramProps = {
  template: "metric_counter",
  canvasFormat: "landscape",
  durationSec: 4,
  fps: 30,
  data: {
    title: "ROUTE DISTANCE REDUCTION",
    from: 13000,
    to: 5000,
    suffix: " MI",
    label: "ATLANTIC TO PACIFIC TRANSIT",
    secondaryLabel: "PREVIOUS CAPE HORN ROUTE",
    secondaryValue: "13,000 MI",
  },
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="MotionDiagram"
        component={SceneRouter}
        durationInFrames={120}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={DEFAULT_PROPS}
        calculateMetadata={({ props }) => {
          const fps =
            typeof props.fps === "number" && props.fps > 0
              ? Math.round(props.fps)
              : 30;
          const durationSec =
            typeof props.durationSec === "number" && props.durationSec > 0
              ? props.durationSec
              : 4;
          const isPortrait = props.canvasFormat === "portrait";
          return {
            durationInFrames: Math.max(1, Math.round(durationSec * fps)),
            fps,
            width: isPortrait ? 1080 : 1920,
            height: isPortrait ? 1920 : 1080,
          };
        }}
      />
    </>
  );
};
