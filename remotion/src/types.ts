export type CanvasFormat = "landscape" | "portrait";

export type TemplateName =
  | "scale_comparison"
  | "metric_counter"
  | "timeline_step"
  | "process_flow"
  | "layered_svg"
  | "annotated_media"
  | "split_compare"
  | "physics_curve";

export interface ScaleComparisonItem {
  label: string;
  value: number;
  unit?: string;
  highlight?: boolean;
}

export interface ScaleComparisonData {
  title: string;
  subtitle?: string;
  items: ScaleComparisonItem[];
}

export interface MetricCounterBar {
  label: string;
  value: number;
  highlight?: boolean;
}

export interface MetricCounterData {
  title?: string;
  from: number;
  to: number;
  prefix?: string;
  suffix?: string;
  label: string;
  decimals?: number;
  secondaryLabel?: string;
  secondaryValue?: string;
  deltaText?: string;
  deltaLabel?: string;
  showDelta?: boolean;
  bars?: MetricCounterBar[];
}

export interface TimelineStepItem {
  year: string;
  title: string;
  detail?: string;
  active?: boolean;
}

export interface TimelineStepData {
  title?: string;
  subtitle?: string;
  steps: TimelineStepItem[];
}

export interface ProcessFlowNode {
  title: string;
  sublabel?: string;
  accent?: boolean;
}

export interface ProcessFlowData {
  title?: string;
  subtitle?: string;
  nodes: ProcessFlowNode[];
}

export type SvgAnimationProperty =
  | "translateX"
  | "translateY"
  | "rotate"
  | "scale"
  | "opacity"
  | "strokeDraw"
  | "clipRevealUp";

export type SvgEasingKind = "linear" | "cubicOut" | "cubicInOut";

export interface SvgAnimationTrack {
  targetId: string;
  property: SvgAnimationProperty;
  from: number;
  to: number;
  startPct: number;
  endPct: number;
  easing?: SvgEasingKind;
  originX?: number;
  originY?: number;
}

export interface LayeredSvgData {
  title?: string;
  caption?: string;
  svgMarkup: string;
  tracks: SvgAnimationTrack[];
}

export interface AnnotatedCallout {
  x: number;
  y: number;
  label: string;
  dx?: number;
  dy?: number;
}

export interface AnnotatedDimensionLine {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  label: string;
}

export interface AnnotatedLoupe {
  x: number;
  y: number;
  targetX?: number;
  targetY?: number;
  radius?: number;
  zoom?: number;
  label?: string;
}

export interface AnnotatedMediaData {
  title?: string;
  mediaSrc: string;
  callouts?: AnnotatedCallout[];
  dimensionLines?: AnnotatedDimensionLine[];
  loupe?: AnnotatedLoupe;
}

export interface SplitCompareSide {
  title: string;
  badge: string;
  keyMetric: string;
  bulletPoints: string[];
  barPct?: number;
  accent?: "cyan" | "amber";
}

export interface SplitCompareData {
  title?: string;
  subtitle?: string;
  left: SplitCompareSide;
  right: SplitCompareSide;
}

export interface PhysicsCurvePoint {
  x: number;
  y: number;
}

export interface PhysicsCurveSeries {
  label: string;
  color?: "cyan" | "amber";
  points: PhysicsCurvePoint[];
  calloutValue?: string;
}

export interface PhysicsCurveSafeBand {
  yMin: number;
  yMax: number;
  label?: string;
}

export interface PhysicsCurveData {
  title?: string;
  subtitle?: string;
  xLabel: string;
  yLabel: string;
  xMin?: number;
  xMax?: number;
  yMin?: number;
  yMax?: number;
  safeBand?: PhysicsCurveSafeBand;
  series: PhysicsCurveSeries[];
}

export interface MotionDiagramProps {
  [key: string]: unknown;
  template: TemplateName;
  canvasFormat: CanvasFormat;
  durationSec: number;
  fps: number;
  data:
    | ScaleComparisonData
    | MetricCounterData
    | TimelineStepData
    | ProcessFlowData
    | LayeredSvgData
    | AnnotatedMediaData
    | SplitCompareData
    | PhysicsCurveData
    | Record<string, unknown>;
}
