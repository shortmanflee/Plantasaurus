import { Alert, Anchor, Badge, Button, Card, Group, Modal, SimpleGrid, Stack, Switch, Table, Text, Title, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconPencil } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, S, unwrap } from "../api/client";
import { CustomFieldValues } from "../components/CustomFields";
import { Empty, PageHeader, PlantImage, QueryState, Stars } from "../components/common";
import { DeviceBadge, INVALIDATE_HA, problemText, ROLE_LABELS } from "../components/HomeAssistant";
import { SpotForm, spotTraits } from "../components/LocationForms";
import { useApiMutation } from "../lib/mutations";
import type { HARole } from "../lib/queries";
import { ENVIRONMENTS, EVENT_TYPES, fmtDate, label } from "../lib/labels";

export default function SpotDetail() {
  const id = Number(useParams().id);
  const [editing, setEditing] = useState(false);
  const [showRemoved, setShowRemoved] = useState(false);
  const { data: spot, isLoading, error } = useQuery({
    queryKey: ["spots", id],
    queryFn: () => unwrap(api.GET("/api/v1/spots/{spot_id}", { params: { path: { spot_id: id } } })),
  });
  const { data: areas = [] } = useQuery({ queryKey: ["locations", "areas"], queryFn: () => unwrap(api.GET("/api/v1/areas")) });
  const { data: insights } = useQuery({
    queryKey: ["insights", "spot", id],
    queryFn: () => unwrap(api.GET("/api/v1/spots/{spot_id}/insights", { params: { path: { spot_id: id } } })),
  });

  if (!spot) return <QueryState isLoading={isLoading} error={error} />;
  const area = areas.find((a) => a.id === spot.area_id);
  const history = (insights?.history.filter((h) => showRemoved || h.outcome === "current") ?? []).sort((a, b) => {
    if (a.position_label === b.position_label) return 0;
    if (a.position_label == null) return 1;
    if (b.position_label == null) return -1;
    return a.position_label.localeCompare(b.position_label, undefined, { numeric: true, sensitivity: "base" });
  });

  return (
    <>
      <PageHeader
        title={spot.name}
        subtitle={
          <>
            {area?.name} · {label(ENVIRONMENTS, area?.environment)}
            {spot.archived && " · archived"}
          </>
        }
        actions={
          <Button variant="default" leftSection={<IconPencil size={16} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        }
      />
      <Group gap={4} mb="md">
        {spotTraits(spot).map((t) => (
          <Badge key={t} variant="outline" color="gray" tt="none">
            {t}
          </Badge>
        ))}
      </Group>
      <SpotDevices spot={spot} onEdit={() => setEditing(true)} />
      <SpotRanges spotId={spot.id} />
      {spot.notes && <Text mb="md" style={{ whiteSpace: "pre-wrap" }}>{spot.notes}</Text>}
      <CustomFieldValues entity="spot" value={spot.attributes as Record<string, unknown>} />
      {insights && (
        <Stack>
          <SimpleGrid cols={{ base: 2, sm: 4 }}>
            <Card withBorder>
              <Text size="xs" c="dimmed">Here now</Text>
              <Text fw={700}>{insights.current_count}</Text>
            </Card>
            <Card withBorder>
              <Text size="xs" c="dimmed">Previously here</Text>
              <Text fw={700}>{insights.historic_count}</Text>
            </Card>
            <Card withBorder>
              <Text size="xs" c="dimmed">Died here</Text>
              <Text fw={700}>{insights.deaths}</Text>
            </Card>
            <Card withBorder>
              <Text size="xs" c="dimmed">Avg. rating here</Text>
              <Stars value={insights.avg_overall} />
            </Card>
          </SimpleGrid>
          <Switch
            label="Show removed plants"
            checked={showRemoved}
            onChange={(e) => setShowRemoved(e.currentTarget.checked)}
          />
          {history.length ? (
            <Table>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th></Table.Th>
                  <Table.Th>Plant</Table.Th>
                  <Table.Th>Position</Table.Th>
                  <Table.Th>From</Table.Th>
                  <Table.Th>To</Table.Th>
                  <Table.Th>Days</Table.Th>
                  <Table.Th>Rating</Table.Th>
                  <Table.Th>Outcome</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {history.map((h) => (
                  <Table.Tr key={h.placement_id}>
                    <Table.Td w={48}>
                      <PlantImage mediaId={h.plant_image_media_id} size={36} />
                    </Table.Td>
                    <Table.Td>
                      <Anchor component={Link} to={`/instances/${h.instance_id}`}>
                        {h.nickname || h.plant_name}
                      </Anchor>
                    </Table.Td>
                    <Table.Td>{h.position_label ?? "-"}</Table.Td>
                    <Table.Td>{fmtDate(h.started_at as string)}</Table.Td>
                    <Table.Td>{h.ended_at ? fmtDate(h.ended_at as string) : "now"}</Table.Td>
                    <Table.Td>{Math.round(h.days)}</Table.Td>
                    <Table.Td>
                      <Stars value={h.avg_overall} />
                    </Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={h.outcome === "died" ? "red" : h.outcome === "current" ? "green" : "gray"}>
                        {h.outcome === "current" ? "Here now" : label(EVENT_TYPES, h.outcome)}
                      </Badge>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          ) : (
            <Empty>{insights.history.length ? "No plants are here now." : "Nothing has been planted here yet."}</Empty>
          )}
        </Stack>
      )}
      <Modal opened={editing} onClose={() => setEditing(false)} title="Edit spot" size="lg">
        <SpotForm spot={spot} areas={areas} onDone={() => setEditing(false)} />
      </Modal>
    </>
  );
}

function SpotDevices({ spot, onEdit }: { spot: S["SpotRead"]; onEdit: () => void }) {
  const unassign = useApiMutation(
    (role: HARole): Promise<unknown> =>
      role === "humidity_monitor"
        ? unwrap(
            api.PATCH("/api/v1/areas/{area_id}", {
              params: { path: { area_id: spot.area_id } },
              body: { humidity_monitor_device_id: null },
            }),
          )
        : unwrap(
            api.PATCH("/api/v1/spots/{spot_id}", {
              params: { path: { spot_id: spot.id } },
              body: role === "irrigation_zone" ? { irrigation_zone_device_id: null } : { plant_monitor_device_id: null },
            }),
          ),
    { invalidate: [...INVALIDATE_HA, ["insights"]], success: "Device unassigned" },
  );
  const devices = (
    [
      ["irrigation_zone", spot.irrigation_zone],
      ["plant_monitor", spot.plant_monitor],
      ["humidity_monitor", spot.humidity_monitor],
    ] as const
  ).filter((d): d is readonly [HARole, S["HADeviceRef"]] => !!d[1]);
  if (!devices.length) return null;
  return (
    <Stack gap="xs" mb="md">
      <Group gap="xs">
        {devices.map(([role, device]) => (
          <DeviceBadge key={role} role={role} device={device} note={role === "humidity_monitor" ? "from the area" : undefined} />
        ))}
      </Group>
      {devices
        .filter(([, device]) => device.problem)
        .map(([role, device]) => (
          <Alert key={role} color="orange" icon={<IconAlertTriangle />} title={`${ROLE_LABELS[role]} needs attention`}>
            <Text size="sm" mb="xs">
              “{device.name || device.device_id}” — {problemText(device.problem).toLowerCase()}. Restore it in Home Assistant, or
              choose a different device for this {role === "humidity_monitor" ? "spot's area (all its spots share it)" : "spot"}.
            </Text>
            <Group gap="xs">
              {role === "humidity_monitor" ? (
                <Button size="xs" variant="light" color="orange" component={Link} to="/locations">
                  Edit area
                </Button>
              ) : (
                <Button size="xs" variant="light" color="orange" onClick={onEdit}>
                  Choose another
                </Button>
              )}
              <Button size="xs" variant="subtle" color="orange" loading={unassign.isPending} onClick={() => unassign.mutate(role)}>
                Unassign
              </Button>
            </Group>
          </Alert>
        ))}
    </Stack>
  );
}

const fmtNum = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(1));
const SENSOR_MISSING: Record<S["MetricRange"]["source"], string> = {
  plant_monitor: "No plant monitor on this spot",
  humidity_monitor: "No humidity monitor on this area",
};

/** What every plant here can tolerate: the overlap of their care ranges, and which device measures it. */
function SpotRanges({ spotId }: { spotId: number }) {
  const { data } = useQuery({
    queryKey: ["insights", "ranges", spotId],
    queryFn: () => unwrap(api.GET("/api/v1/spots/{spot_id}/ranges", { params: { path: { spot_id: spotId } } })),
  });
  if (!data?.plant_count) return null;
  return (
    <Card withBorder mb="md">
      <Title order={5}>Tolerable conditions</Title>
      <Text size="sm" c="dimmed" mb="xs">
        The overlap of the care ranges of the {data.plant_count === 1 ? "plant" : `${data.plant_count} plants`} here.
      </Text>
      <Table>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Measure</Table.Th>
            <Table.Th>Tolerable range</Table.Th>
            <Table.Th>Limited by</Table.Th>
            <Table.Th>Measured by</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {data.metrics.map((m) => (
            <MetricRow key={m.metric} m={m} />
          ))}
        </Table.Tbody>
      </Table>
    </Card>
  );
}

function MetricRow({ m }: { m: S["MetricRange"] }) {
  const name = (id: number) => m.plants.find((p) => p.plant_id === id)?.plant_name ?? `#${id}`;
  const names = (ids: number[]) => ids.map(name).join(", ");
  const missing = m.plants.filter((p) => p.min == null && p.max == null).map((p) => p.plant_name);
  const unit = m.unit === "%" ? "%" : ` ${m.unit}`;
  const range =
    m.min == null && m.max == null ? null : m.min == null ? `up to ${fmtNum(m.max!)}${unit}` : m.max == null ? `${fmtNum(m.min)}${unit} or more` : `${fmtNum(m.min)}–${fmtNum(m.max)}${unit}`;
  return (
    <Table.Tr>
      <Table.Td>{m.label}</Table.Td>
      <Table.Td>
        {m.conflict ? (
          <Tooltip label={`${names(m.min_limited_by)} needs at least ${fmtNum(m.min!)}${unit}, but ${names(m.max_limited_by)} tolerates at most ${fmtNum(m.max!)}${unit}`}>
            <Badge color="red" variant="light" tt="none" leftSection={<IconAlertTriangle size={12} />}>
              No overlap
            </Badge>
          </Tooltip>
        ) : range ? (
          <Text size="sm" fw={600}>{range}</Text>
        ) : (
          <Text size="sm" c="dimmed">No plant data</Text>
        )}
        {missing.length > 0 && range && (
          <Text size="xs" c="dimmed">No data for {missing.join(", ")}</Text>
        )}
      </Table.Td>
      <Table.Td>
        <Text size="sm">
          {m.min_limited_by.length > 0 && <>min: {names(m.min_limited_by)}</>}
          {m.min_limited_by.length > 0 && m.max_limited_by.length > 0 && <br />}
          {m.max_limited_by.length > 0 && <>max: {names(m.max_limited_by)}</>}
        </Text>
      </Table.Td>
      <Table.Td>
        {m.sensor ? (
          <DeviceBadge role={m.source} device={m.sensor} note={m.source === "humidity_monitor" ? "from the area" : undefined} />
        ) : (
          <Text size="xs" c="dimmed">{SENSOR_MISSING[m.source]}</Text>
        )}
      </Table.Td>
    </Table.Tr>
  );
}
