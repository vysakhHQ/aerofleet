import { useMemo } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { TelemetryResponse } from "../types/api";
import { formatUtcTime } from "../utils/format";

interface TelemetryChartsProps {
  droneName: string | null;
  points: TelemetryResponse[];
  maxPoints: number;
}

interface ChartPoint {
  time: string;
  battery: number;
  altitude: number;
  speed: number | null;
}

const TOOLTIP_STYLE = {
  backgroundColor: "#0c0c0b",
  border: "1px solid #3a3832",
  borderRadius: "0px",
  fontSize: "10px",
  fontFamily: '"IBM Plex Mono", ui-monospace, monospace',
  color: "#ece9e1",
  boxShadow: "none",
};

function ChartColumn({
  title,
  unit,
  latestValue,
  children,
}: {
  title: string;
  unit: string;
  latestValue: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-col px-0 py-1 md:px-4 md:first:pl-0 md:last:pr-0">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <span className="font-mono text-[9px] font-medium tracking-[0.16em] text-[#878379] uppercase">
          {title} <span className="text-[#5f5c54]">({unit})</span>
        </span>
        <span className="font-mono text-[11px] font-medium text-[#ece9e1] tabular-nums">
          {latestValue}
        </span>
      </div>
      <div className="h-[138px] w-full min-w-0">{children}</div>
    </div>
  );
}

export function TelemetryCharts({ droneName, points, maxPoints }: TelemetryChartsProps) {
  const data = useMemo<ChartPoint[]>(
    () =>
      points.map((pt) => ({
        time: formatUtcTime(pt.recorded_at).replace(" UTC", ""),
        battery: pt.battery_pct,
        altitude: pt.altitude_m,
        speed: pt.ground_speed_mps,
      })),
    [points],
  );

  const last = data.length > 0 ? data[data.length - 1] : null;

  return (
    <div className="flex h-full flex-col">
      <div className="mb-2.5 flex items-center justify-between md:hidden">
        <span className="font-mono text-[10px] tracking-[0.12em] text-[#a6a297] uppercase">
          {droneName ? `History — ${droneName}` : "Telemetry History"}
        </span>
        <span className="font-mono text-[10px] text-[#878379] tabular-nums">
          {points.length} / {maxPoints}
        </span>
      </div>

      {data.length === 0 ? (
        <div className="flex h-[156px] items-center justify-center border border-[#252420] bg-[#0e0e0c] font-mono text-[11px] text-[#878379]">
          {droneName
            ? "No historical telemetry samples recorded yet."
            : "Select a drone to view telemetry charts."}
        </div>
      ) : (
        <div className="grid grid-cols-1 divide-y divide-[#252420] md:grid-cols-3 md:divide-x md:divide-y-0">
          <ChartColumn
            title="Battery"
            unit="%"
            latestValue={last ? `${last.battery.toFixed(1)}%` : "—"}
          >
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data} margin={{ top: 4, right: 24, bottom: 0, left: -18 }}>
                <CartesianGrid stroke="#22211d" vertical={false} />
                <XAxis
                  dataKey="time"
                  tick={{ fontSize: 9, fill: "#878379", fontFamily: "IBM Plex Mono, monospace" }}
                  axisLine={{ stroke: "#252420" }}
                  tickLine={false}
                  minTickGap={28}
                />
                <YAxis
                  domain={[0, 100]}
                  tick={{ fontSize: 9, fill: "#878379", fontFamily: "IBM Plex Mono, monospace" }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip contentStyle={TOOLTIP_STYLE} />
                <Area
                  type="monotone"
                  dataKey="battery"
                  stroke="#68b287"
                  fill="#68b287"
                  fillOpacity={0.1}
                  strokeWidth={1.5}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </ChartColumn>

          <ChartColumn
            title="Altitude"
            unit="m"
            latestValue={last ? `${last.altitude.toFixed(1)} m` : "—"}
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 4, right: 24, bottom: 0, left: -10 }}>
                <CartesianGrid stroke="#22211d" vertical={false} />
                <XAxis
                  dataKey="time"
                  tick={{ fontSize: 9, fill: "#878379", fontFamily: "IBM Plex Mono, monospace" }}
                  axisLine={{ stroke: "#252420" }}
                  tickLine={false}
                  minTickGap={28}
                />
                <YAxis
                  tick={{ fontSize: 9, fill: "#878379", fontFamily: "IBM Plex Mono, monospace" }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip contentStyle={TOOLTIP_STYLE} />
                <Line
                  type="monotone"
                  dataKey="altitude"
                  stroke="#ece9e1"
                  strokeWidth={1.5}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </ChartColumn>

          <ChartColumn
            title="Ground Speed"
            unit="m/s"
            latestValue={last && last.speed !== null ? `${last.speed.toFixed(2)} m/s` : "—"}
          >
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 4, right: 24, bottom: 0, left: -16 }}>
                <CartesianGrid stroke="#22211d" vertical={false} />
                <XAxis
                  dataKey="time"
                  tick={{ fontSize: 9, fill: "#878379", fontFamily: "IBM Plex Mono, monospace" }}
                  axisLine={{ stroke: "#252420" }}
                  tickLine={false}
                  minTickGap={28}
                />
                <YAxis
                  domain={[0, "auto"]}
                  tick={{ fontSize: 9, fill: "#878379", fontFamily: "IBM Plex Mono, monospace" }}
                  axisLine={false}
                  tickLine={false}
                />
                <Tooltip contentStyle={TOOLTIP_STYLE} />
                <Line
                  type="monotone"
                  dataKey="speed"
                  stroke="#c99a4e"
                  strokeWidth={1.5}
                  dot={false}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </ChartColumn>
        </div>
      )}
    </div>
  );
}
