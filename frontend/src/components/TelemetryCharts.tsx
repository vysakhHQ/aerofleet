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

function ChartCard({
  title,
  unit,
  children,
}: {
  title: string;
  unit: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col rounded border border-[#1e293b] bg-[#0e141c] p-2.5">
      <div className="mb-1 flex items-center justify-between">
        <span className="text-[10px] font-semibold tracking-wider text-slate-300 uppercase">
          {title}
        </span>
        <span className="font-mono text-[10px] text-slate-500">{unit}</span>
      </div>
      <div className="h-[145px] w-full min-w-0">{children}</div>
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

  return (
    <div className="flex h-full flex-col">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[11px] font-semibold tracking-wider text-slate-300 uppercase">
          Telemetry History {droneName ? `— ${droneName}` : ""}
        </span>
        <span className="font-mono text-[10px] text-slate-400 tabular-nums">
          {points.length} / {maxPoints} samples
        </span>
      </div>

      {data.length === 0 ? (
        <div className="flex h-[170px] items-center justify-center rounded border border-[#1e293b] bg-[#0e141c] text-xs text-slate-400">
          {droneName
            ? "No historical telemetry samples recorded yet."
            : "Select a drone to view telemetry charts."}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
          <ChartCard title="Battery" unit="%">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -18 }}>
                <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                <XAxis dataKey="time" tick={{ fontSize: 10, fill: "#64748b" }} minTickGap={24} />
                <YAxis domain={[0, 100]} tick={{ fontSize: 10, fill: "#64748b" }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    fontSize: "11px",
                    color: "#e2e8f0",
                  }}
                />
                <Area
                  type="monotone"
                  dataKey="battery"
                  stroke="#34d399"
                  fill="#34d399"
                  fillOpacity={0.14}
                  strokeWidth={1.75}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Altitude" unit="m">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -12 }}>
                <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                <XAxis dataKey="time" tick={{ fontSize: 10, fill: "#64748b" }} minTickGap={24} />
                <YAxis tick={{ fontSize: 10, fill: "#64748b" }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    fontSize: "11px",
                    color: "#e2e8f0",
                  }}
                />
                <Line
                  type="monotone"
                  dataKey="altitude"
                  stroke="#38bdf8"
                  strokeWidth={1.75}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>

          <ChartCard title="Ground Speed" unit="m/s">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -16 }}>
                <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
                <XAxis dataKey="time" tick={{ fontSize: 10, fill: "#64748b" }} minTickGap={24} />
                <YAxis domain={[0, "auto"]} tick={{ fontSize: 10, fill: "#64748b" }} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    fontSize: "11px",
                    color: "#e2e8f0",
                  }}
                />
                <Line
                  type="monotone"
                  dataKey="speed"
                  stroke="#fbbf24"
                  strokeWidth={1.75}
                  dot={false}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </ChartCard>
        </div>
      )}
    </div>
  );
}
