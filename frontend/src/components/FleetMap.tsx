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
    ? `<circle cx="18" cy="18" r="15" fill="rgba(12,12,11,0.55)" stroke="#ece9e1" stroke-width="1.25" />
       <circle cx="18" cy="18" r="11" fill="none" stroke="#c99a4e" stroke-width="1" stroke-dasharray="2 2" />`
    : `<circle cx="18" cy="18" r="11" fill="rgba(12,12,11,0.78)" stroke="${color}" stroke-width="1.25" />`;

  return L.divIcon({
    className: "af-drone-marker",
    iconSize: [36, 36],
    iconAnchor: [18, 18],
    html: `<svg width="36" height="36" viewBox="0 0 36 36" xmlns="http://www.w3.org/2000/svg">
      ${ring}
      <g transform="rotate(${rotation.toFixed(1)} 18 18)">
        <polygon points="18,9 23.5,24 18,21 12.5,24" fill="${color}" stroke="#0c0c0b" stroke-width="0.9" />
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
    map.fitBounds(bounds, { padding: [52, 52], maxZoom: 16, animate: false });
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
      className="af-map-container relative flex h-[380px] min-h-[340px] flex-col overflow-hidden bg-[#0a0a09] lg:h-auto lg:min-h-0"
      aria-label="Live fleet map"
    >
      {/* Subtle optical corner ticks framing the cartographic instrument */}
      <div
        className="pointer-events-none absolute top-2 left-2 z-[450] h-2.5 w-2.5 border-t border-l border-[#a6a297]/40"
        aria-hidden="true"
      />
      <div
        className="pointer-events-none absolute top-2 right-2 z-[450] h-2.5 w-2.5 border-t border-r border-[#a6a297]/40"
        aria-hidden="true"
      />
      <div
        className="pointer-events-none absolute bottom-2 left-2 z-[450] h-2.5 w-2.5 border-b border-l border-[#a6a297]/40"
        aria-hidden="true"
      />

      <div className="absolute top-3 right-3 z-[500] flex items-center gap-1.5">
        {mappedDrones.missingGpsCount > 0 && (
          <span className="border border-[#d4a14d]/40 bg-[#0c0c0b]/92 px-2 py-1 font-mono text-[10px] tracking-[0.06em] text-[#dfb367]">
            {mappedDrones.missingGpsCount} no GPS
          </span>
        )}
        <span className="border border-[#3a3832] bg-[#0c0c0b]/92 px-2 py-1 font-mono text-[10px] tracking-[0.06em] text-[#a6a297] tabular-nums">
          {mappedDrones.valid.length} mapped
        </span>
        {positions.length > 0 && (
          <button
            type="button"
            onClick={handleFitFleet}
            className="border border-[#3a3832] bg-[#131311]/95 px-2.5 py-1 font-mono text-[10px] tracking-[0.08em] text-[#ece9e1] uppercase transition-colors hover:border-[#c99a4e] hover:text-[#c99a4e]"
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
            pathOptions={{ color: "#c99a4e", weight: 1.75, opacity: 0.85 }}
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
              <Tooltip direction="top" offset={[0, -18]} className="af-drone-tooltip">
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
        <div className="pointer-events-none absolute right-0 bottom-10 left-0 z-[450] flex justify-center px-4">
          <div className="border border-[#3a3832] bg-[#0c0c0b]/92 px-3.5 py-2 text-center font-mono text-[10px] tracking-[0.06em] text-[#a6a297]">
            Waiting for valid GPS telemetry fixes. Drones without GPS data are excluded from the map.
          </div>
        </div>
      )}
    </section>
  );
}
