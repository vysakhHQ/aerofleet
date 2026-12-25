import L from "leaflet";
import { useEffect, useMemo, useRef, useState } from "react";
import { MapContainer, Marker, Polyline, TileLayer, Tooltip, useMap } from "react-leaflet";
import type { AppEnvConfig } from "../config/env";
import { computeLiveLinkStatus, hasValidGpsFix } from "../state/fleetSelectors";
import type { DroneResponse, LiveLinkStatus, TelemetryResponse } from "../types/api";
import { formatNumber, LINK_STATUS_META } from "../utils/format";

interface FleetMapProps {
  drones: DroneResponse[];
  latestTelemetry: Record<string, TelemetryResponse>;
  history: Record<string, TelemetryResponse[]>;
  selectedDroneId: string | null;
  nowMs: number;
  config: Pick<AppEnvConfig, "onlineThresholdMs" | "staleThresholdMs">;
  onSelectDrone: (droneId: string) => void;
}

const DEFAULT_CENTER: [number, number] = [12.9716, 77.5946];

function createDroneMarkerIcon(
  headingDeg: number | null,
  status: LiveLinkStatus,
  selected: boolean,
): L.DivIcon {
  const color = LINK_STATUS_META[status].hex;
  const rotation = headingDeg !== null && Number.isFinite(headingDeg) ? headingDeg : 0;
  const ring = selected
    ? `<circle cx="16" cy="16" r="14" fill="none" stroke="#f8fafc" stroke-width="2" />`
    : `<circle cx="16" cy="16" r="12" fill="rgba(11,15,20,0.75)" stroke="${color}" stroke-width="1.5" />`;

  return L.divIcon({
    className: "af-drone-marker",
    iconSize: [32, 32],
    iconAnchor: [16, 16],
    html: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg">
      ${ring}
      <g transform="rotate(${rotation.toFixed(1)} 16 16)">
        <polygon points="16,6 22,22 16,19 10,22" fill="${color}" stroke="#0b0f14" stroke-width="1" />
      </g>
    </svg>`,
  });
}

function FitBoundsController({
  positions,
  fitTrigger,
}: {
  positions: Array<[number, number]>;
  fitTrigger: number;
}) {
  const map = useMap();
  const hasAutoFittedRef = useRef(false);

  useEffect(() => {
    if (positions.length === 0) return;
    if (hasAutoFittedRef.current && fitTrigger === 0) return;

    hasAutoFittedRef.current = true;
    if (positions.length === 1) {
      map.setView(positions[0], Math.max(map.getZoom(), 15), { animate: false });
      return;
    }
    const bounds = L.latLngBounds(positions);
    map.fitBounds(bounds, { padding: [48, 48], maxZoom: 16, animate: false });
  }, [map, positions, fitTrigger]);

  return null;
}

export function FleetMap({
  drones,
  latestTelemetry,
  history,
  selectedDroneId,
  nowMs,
  config,
  onSelectDrone,
}: FleetMapProps) {
  const [fitTrigger, setFitTrigger] = useState(0);

  const mappedDrones = useMemo(() => {
    const valid: Array<{
      drone: DroneResponse;
      telemetry: TelemetryResponse;
      status: LiveLinkStatus;
      position: [number, number];
    }> = [];
    let missingGpsCount = 0;

    for (const drone of drones) {
      const telemetry = latestTelemetry[drone.id];
      if (!hasValidGpsFix(telemetry)) {
        missingGpsCount += 1;
        continue;
      }
      valid.push({
        drone,
        telemetry,
        status: computeLiveLinkStatus(drone, telemetry, nowMs, config),
        position: [telemetry.latitude, telemetry.longitude],
      });
    }

    return { valid, missingGpsCount };
  }, [drones, latestTelemetry, nowMs, config]);

  const positions = useMemo(
    () => mappedDrones.valid.map((item) => item.position),
    [mappedDrones.valid],
  );

  const selectedTrack = useMemo(() => {
    if (!selectedDroneId) return [];
    const points = history[selectedDroneId] ?? [];
    return points
      .filter((pt) => hasValidGpsFix(pt))
      .map((pt): [number, number] => [pt.latitude, pt.longitude]);
  }, [history, selectedDroneId]);

  const handleFitFleet = () => {
    setFitTrigger((count) => count + 1);
  };

  return (
    <section
      className="af-map-container relative flex min-h-[340px] flex-col bg-[#0d131a]"
      aria-label="Live fleet map"
    >
      <div className="absolute top-2.5 right-2.5 z-[500] flex items-center gap-2">
        {mappedDrones.missingGpsCount > 0 && (
          <span className="rounded border border-amber-500/40 bg-[#0b0f14]/90 px-2 py-1 font-mono text-[10px] text-amber-300">
            {mappedDrones.missingGpsCount} without GPS fix
          </span>
        )}
        <span className="rounded border border-slate-700 bg-[#0b0f14]/90 px-2 py-1 font-mono text-[10px] text-slate-300">
          {mappedDrones.valid.length} mapped
        </span>
        {positions.length > 0 && (
          <button
            type="button"
            onClick={handleFitFleet}
            className="rounded border border-slate-700 bg-[#111821]/95 px-2 py-1 font-mono text-[10px] text-slate-200 hover:border-slate-500 hover:bg-slate-800"
          >
            Fit Fleet
          </button>
        )}
      </div>

      <MapContainer
        center={DEFAULT_CENTER}
        zoom={14}
        className="h-full w-full flex-1"
        zoomControl
        attributionControl
      >
        <TileLayer
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        />

        <FitBoundsController positions={positions} fitTrigger={fitTrigger} />

        {selectedTrack.length >= 2 && (
          <Polyline
            positions={selectedTrack}
            pathOptions={{ color: "#38bdf8", weight: 2, opacity: 0.75 }}
          />
        )}

        {mappedDrones.valid.map(({ drone, telemetry, status, position }) => {
          const isSelected = drone.id === selectedDroneId;
          return (
            <Marker
              key={drone.id}
              position={position}
              icon={createDroneMarkerIcon(telemetry.heading_deg, status, isSelected)}
              zIndexOffset={isSelected ? 1000 : 0}
              eventHandlers={{
                click: () => onSelectDrone(drone.id),
              }}
            >
              <Tooltip direction="top" offset={[0, -14]} className="af-drone-tooltip">
                <span>
                  {drone.name} · {formatNumber(telemetry.altitude_m, 0, "m")} ·{" "}
                  {formatNumber(telemetry.battery_pct, 0, "%")}
                </span>
              </Tooltip>
            </Marker>
          );
        })}
      </MapContainer>

      {mappedDrones.valid.length === 0 && (
        <div className="pointer-events-none absolute inset-0 z-[450] flex items-center justify-center bg-[#0b0f14]/65">
          <div className="rounded border border-slate-700 bg-[#111821] px-4 py-3 text-center text-xs text-slate-300">
            Waiting for valid GPS telemetry fixes. Drones without GPS data are excluded from the map.
          </div>
        </div>
      )}
    </section>
  );
}
