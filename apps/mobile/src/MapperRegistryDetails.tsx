import { useState } from 'react';
import { Button, Text, TextInput, View } from 'react-native';
import { randomUUID } from 'expo-crypto';
import type { components } from '@doorstep/shared/api-types';

type Schema = components['schemas'];
type Service = Schema['ServiceRecord'];
type Operation = Omit<Schema['SyncOperation'], 'seq'>;
const kinds: Service['type'][] = ['water', 'electricity', 'sanitation', 'drainage', 'waste', 'other'];
const qualities: NonNullable<Service['quality']>[] = ['good', 'fair', 'poor', 'none'];

export function MapperRegistryDetails({ structure, services, busy, onQueue }: {
  structure: Schema['StructureDetail']; services: Service[]; busy: boolean; onQueue: (op: Operation) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [colour, setColour] = useState(structure.colour ?? '');
  const [name, setName] = useState(structure.landmarkName ?? '');
  const [editing, setEditing] = useState<Service>();
  const [type, setType] = useState<Service['type']>('water');
  const [unitId, setUnit] = useState<string>();
  const [source, setSource] = useState('');
  const [hours, setHours] = useState('');
  const [shared, setShared] = useState('');
  const [quality, setQuality] = useState<Service['quality']>();
  const [message, setMessage] = useState('');

  function queue(op: Pick<Operation, 'type' | 'payload'>) {
    return onQueue({ ...op, clientOpId: randomUUID(), capturedAt: new Date().toISOString() });
  }

  async function save() {
    const number = hours.trim() ? Number(hours) : null;
    const count = shared.trim() ? Number(shared) : null;
    if ((number !== null && (!Number.isFinite(number) || number < 0 || number > 24)) ||
        (count !== null && (!Number.isSafeInteger(count) || count < 0))) {
      setMessage('Enter hours between 0 and 24 and a whole-number sharing count.');
      return;
    }
    setMessage('');
    await queue({ type: 'service_record.upsert', payload: { serviceRecordId: editing?.id ?? randomUUID(),
      structureId: structure.id, unitId: editing?.unitId ?? unitId, type, source: source.trim(),
      supplyHours: number, quality, sharedWithCount: count } });
    setEditing(undefined);
    setSource('');
    setHours('');
    setShared('');
    setQuality(undefined);
  }

  return <View style={{ gap: 8 }}>
    <Button title={open ? 'Hide building details' : 'Edit building and service details'} onPress={() => setOpen(!open)} />
    {open && <>
      <TextInput accessibilityLabel="Building landmark" placeholder="Building landmark" maxLength={80}
        value={name} onChangeText={setName} />
      <TextInput accessibilityLabel="Building colour" placeholder="Building colour" maxLength={30}
        value={colour} onChangeText={setColour} />
      <Button title="Queue building edit" disabled={busy} onPress={() => void queue({ type: 'structure.update',
        payload: { structureId: structure.id, baseVersion: structure.version, fields: {
          ...(name.trim() !== (structure.landmarkName ?? '') ? { landmarkName: name.trim() || null } : {}),
          ...(colour.trim() !== (structure.colour ?? '') ? { colour: colour.trim() || null } : {}),
        } } })} />
      <Text accessibilityRole="header">Services</Text>
      {services.map(item => <View key={item.id}>
        <Text>{item.type} · {item.source}{item.supplyHours != null && ' · ' + item.supplyHours + ' h'}</Text>
        <Button title="Edit measurement" disabled={busy} onPress={() => {
          setEditing(item); setType(item.type); setUnit(item.unitId ?? undefined); setSource(item.source);
          setHours(item.supplyHours?.toString() ?? ''); setShared(item.sharedWithCount?.toString() ?? ''); setQuality(item.quality);
        }} />
        <Button title="Still true" disabled={busy} onPress={() => void queue({
          type: 'service_record.verify', payload: { serviceRecordId: item.id, stillTrue: true },
        })} />
        <Button title="Changed" disabled={busy} onPress={() => void queue({
          type: 'service_record.verify', payload: { serviceRecordId: item.id, stillTrue: false },
        })} />
      </View>)}
      <Text>{editing ? 'Update measurement' : 'New service measurement'}</Text>
      <Button title={'Service · ' + type} disabled={busy} onPress={() => setType(kinds[(kinds.indexOf(type) + 1) % kinds.length])} />
      <Button title={unitId ? 'Use building-wide measurement' : 'Whole building selected'} disabled={busy || Boolean(editing)}
        onPress={() => setUnit(undefined)} />
      {structure.units.filter(unit => unit.status === 'active').map(unit => <Button key={unit.id} disabled={busy || Boolean(editing)}
        title={'Unit ' + unit.number + (unit.id === unitId ? ' selected' : '')} onPress={() => setUnit(unit.id)} />)}
      <TextInput accessibilityLabel="Service source" placeholder="Source, such as shared tap" maxLength={40}
        value={source} onChangeText={setSource} />
      <TextInput accessibilityLabel="Hours supplied per day" placeholder="Hours supplied per day" keyboardType="decimal-pad"
        value={hours} onChangeText={setHours} />
      <TextInput accessibilityLabel="Number sharing the service" placeholder="Number sharing" keyboardType="number-pad"
        value={shared} onChangeText={setShared} />
      <Button title={'Quality · ' + (quality ?? 'unspecified')} disabled={busy}
        onPress={() => setQuality(qualities[quality ? qualities.indexOf(quality) + 1 : 0] ?? null)} />
      <Button title="Queue service measurement" disabled={busy || !source.trim()} onPress={() => void save()} />
      {message && <Text accessibilityLiveRegion="polite">{message}</Text>}
    </>}
  </View>;
}