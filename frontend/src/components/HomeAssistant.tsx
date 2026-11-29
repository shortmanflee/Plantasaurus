import { Alert, Anchor, Badge, Button, Group, List, Select, Stack, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconDroplet, IconHeartRateMonitor, IconMist } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { api, S, unwrap } from "../api/client";
import { fromNow } from "../lib/labels";
import { useApiMutation } from "../lib/mutations";
import { HARole, useHADevices, useHAIssues, useHAStatus } from "../lib/queries";

export const ROLE_LABELS: Record<HARole, string> = {
  irrigation_zone: "Irrigation zone",
  plant_monitor: "Plant monitor",
  humidity_monitor: "Humidity monitor",
};
const ROLE_ICONS = { irrigation_zone: IconDroplet, plant_monitor: IconHeartRateMonitor, humidity_monitor: IconMist };
const ROLE_COLORS: Record<HARole, string> = { irrigation_zone: "blue", plant_monitor: "teal", humidity_monitor: "cyan" };

function roleLabel(status: S["HAStatus"] | undefined, role: HARole): string | undefined {
  if (!status) return undefined;
  return { irrigation_zone: status.irrigation_label, plant_monitor: status.monitor_label, humidity_monitor: status.humidity_label }[role];
}

export const INVALIDATE_HA = [["homeassistant"], ["locations"], ["spots"]];

export function problemText(problem: S["HADeviceRef"]["problem"]): string {
  return problem === "deleted" ? "Removed from Home Assistant" : "No longer labelled in Home Assistant";
}

const deviceLabel = (name: string | null | undefined, id: string) => name || id;

/** Select for an HA device. Keeps the current (possibly missing) device selectable so it can be seen and cleared. */
export function DevicePicker({
  role,
  value,
  onChange,
  current,
  spotId,
  description,
}: {
  role: HARole;
  value: string | null;
  onChange: (v: string | null) => void;
  current?: S["HADeviceRef"] | null;
  spotId?: number;
  description?: string;
}) {
  const { data: status } = useHAStatus();
  const { data: devices = [], isFetching, error } = useHADevices(role, !!status?.configured);
  const label = roleLabel(status, role);

  const data = devices.map((d) => {
    const taken = role === "plant_monitor" && d.assigned_spot_ids.some((id) => id !== spotId);
    return {
      value: d.device_id,
      label: `${deviceLabel(d.name, d.device_id)}${d.area_name ? ` (${d.area_name})` : ""}${taken ? " · in another spot" : ""}`,
      disabled: taken,
    };
  });
  if (current && !data.some((d) => d.value === current.device_id)) {
    data.unshift({
      value: current.device_id,
      label: `${deviceLabel(current.name, current.device_id)} · ${current.problem ? "missing" : "unavailable"}`,
      disabled: false,
    });
  }

  return (
    <Select
      label={ROLE_LABELS[role]}
      description={[label && `HA devices labelled “${label}”`, description].filter(Boolean).join(". ") || undefined}
      placeholder={isFetching ? "Loading from Home Assistant…" : data.length ? "None" : "No labelled devices found"}
      data={data}
      value={value}
      onChange={onChange}
      clearable
      searchable
      error={error ? error.message : current?.problem && value === current.device_id ? problemText(current.problem) : undefined}
      leftSection={(() => {
        const Icon = ROLE_ICONS[role];
        return <Icon size={16} />;
      })()}
    />
  );
}

/** Badge for an assigned device, turning into a warning when it has gone from HA. */
export function DeviceBadge({ role, device, note }: { role: HARole; device: S["HADeviceRef"]; note?: string }) {
  const Icon = device.problem ? IconAlertTriangle : ROLE_ICONS[role];
  const title = note ? `${ROLE_LABELS[role]} (${note})` : ROLE_LABELS[role];
  const badge = (
    <Badge
      variant="light"
      color={device.problem ? "orange" : ROLE_COLORS[role]}
      leftSection={<Icon size={12} />}
      tt="none"
    >
      {deviceLabel(device.name, device.device_id)}
    </Badge>
  );
  return <Tooltip label={device.problem ? `${title}: ${problemText(device.problem)}` : title}>{badge}</Tooltip>;
}

export function spotHasDeviceProblem(spot: Pick<S["SpotRead"], "irrigation_zone" | "plant_monitor">): boolean {
  return !!(spot.irrigation_zone?.problem || spot.plant_monitor?.problem);
}

/** Lists spots/areas whose assigned device has gone from HA, with a quick "unassign". */
export function HAIssuesAlert() {
  const { data: status } = useHAStatus();
  const { data: issues = [] } = useHAIssues(!!status?.issue_count);
  const unassign = useApiMutation(
    (issue: S["HAIssue"]): Promise<unknown> =>
      issue.spot_id == null
        ? unwrap(
            api.PATCH("/api/v1/areas/{area_id}", {
              params: { path: { area_id: issue.area_id } },
              body: { humidity_monitor_device_id: null },
            }),
          )
        : unwrap(
            api.PATCH("/api/v1/spots/{spot_id}", {
              params: { path: { spot_id: issue.spot_id } },
              body: issue.role === "irrigation_zone" ? { irrigation_zone_device_id: null } : { plant_monitor_device_id: null },
            }),
          ),
    { invalidate: INVALIDATE_HA, success: "Device unassigned" },
  );
  if (!issues.length) return null;
  return (
    <Alert color="orange" icon={<IconAlertTriangle />} title="Home Assistant devices need attention" mb="md">
      <Stack gap="xs">
        <Text size="sm">
          These devices have been removed from Home Assistant or lost their label. Restore them in Home Assistant, or pick a
          different device for the spot or area.
        </Text>
        <List size="sm" spacing={4}>
          {issues.map((i) => (
            <List.Item key={`${i.area_id}-${i.spot_id}-${i.role}`}>
              <Group gap="xs" wrap="wrap">
                <Anchor component={Link} to={i.spot_id == null ? "/locations" : `/spots/${i.spot_id}`} size="sm">
                  {i.area_name}
                  {i.spot_name && ` → ${i.spot_name}`}
                </Anchor>
                <Text size="sm">
                  {ROLE_LABELS[i.role].toLowerCase()} “{deviceLabel(i.device_name, i.device_id)}”: {problemText(i.problem).toLowerCase()}
                  {i.missing_since && ` (${fromNow(i.missing_since)})`}
                </Text>
                <Button size="compact-xs" variant="subtle" color="orange" loading={unassign.isPending} onClick={() => unassign.mutate(i)}>
                  Unassign
                </Button>
              </Group>
            </List.Item>
          ))}
        </List>
      </Stack>
    </Alert>
  );
}
