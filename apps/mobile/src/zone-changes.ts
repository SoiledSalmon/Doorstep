import type { components } from '@doorstep/shared/api-types';

type ZonePackage = components['schemas']['ZonePackage'];
type Change = components['schemas']['SyncChange'];

function upsert<T extends { id: string }>(items: T[], id: string, value?: T): T[] {
  if (!value) return items.filter(item => item.id !== id);
  return items.some(item => item.id === id)
    ? items.map(item => item.id === id ? value : item)
    : [...items, value];
}

export function applyZoneChanges(snapshot: ZonePackage, page: Change[], cursor: string): ZonePackage {
  let { structures, accessPoints, tasks, zone } = snapshot;
  for (const change of page) {
    const data = change.action === 'archive' ? undefined : change.data;
    const id = change.entityId;
    switch (change.entityType) {
      case 'structure': {
        const record = data as components['schemas']['Structure'] | undefined;
        if (record && record.zoneId !== zone.id) break;
        const prior = structures.find(item => item.id === id);
        structures = upsert(structures, id, record && {
          ...record, entrances: prior?.entrances ?? [], units: prior?.units ?? [], photoIds: prior?.photoIds ?? [],
        });
        break;
      }
      case 'entrance': {
        const entry = data as components['schemas']['Entrance'] | undefined;
        structures = structures.map(item => !entry || entry.structureId === item.id
          ? { ...item, entrances: upsert(item.entrances, id, entry) } : item);
        break;
      }
      case 'unit': {
        const unit = data as components['schemas']['Unit'] | undefined;
        structures = structures.map(item => !unit || unit.structureId === item.id
          ? { ...item, units: upsert(item.units, id, unit) } : item);
        break;
      }
      case 'photo': {
        const photo = data as components['schemas']['SyncPhoto'] | undefined;
        structures = structures.map(item => {
          const photoIds = item.photoIds.filter(photoId => photoId !== id);
          if (photo?.structureId === item.id) photoIds.push(id);
          return { ...item, photoIds };
        });
        break;
      }
      case 'access_point': {
        const point = data as components['schemas']['AccessPoint'] | undefined;
        if (!point || point.zoneId === zone.id) accessPoints = upsert(accessPoints, id, point);
        break;
      }
      case 'task': {
        const task = data as components['schemas']['VerificationTask'] | undefined;
        if (!task || task.zoneId === zone.id) tasks = upsert(tasks, id, task);
        break;
      }
      case 'zone':
        if (data && id === zone.id) zone = data as components['schemas']['Zone'];
        break;
    }
  }
  return { ...snapshot, structures, tasks, accessPoints, zone, cursor };
}
