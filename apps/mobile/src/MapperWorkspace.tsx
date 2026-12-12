import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Text, TextInput, View } from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { MapperRegistryDetails } from './MapperRegistryDetails';
import { ConsentCapture } from './ConsentCapture';
import { storeConsent } from './consent-queue';
import { queueBuildingPhoto } from './mapper-photos';
import * as Location from 'expo-location';
import { randomUUID } from 'expo-crypto';
import { useSQLiteContext } from 'expo-sqlite';
import { createDoorstepClient } from '@doorstep/shared/api';
import type { components } from '@doorstep/shared/api-types';
import { downloadZone, MapperRequestError, readCachedZone, syncMapper } from './mapper-sync';
import { currentWalk, finishWalk, startWalk } from './walk-recording';
import { zoneContains } from './zone-boundary';
import { enqueueOperation, readPendingOperations } from './storage/sync-queue';

type Zone = components['schemas']['Zone'];
type ZonePackage = components['schemas']['ZonePackage'];
type Task = components['schemas']['VerificationTask'];
type TaskResult = components['schemas']['OpTaskComplete']['result'];
type Fix = components['schemas']['Fix'];
type Session = components['schemas']['Session'];
type Credentials = { session: Session; deviceId: string };

export function MapperWorkspace({ origin, deviceId, online, onSaved }: {
  origin: string;
  deviceId: string;
  online: () => Promise<Credentials>;
  onSaved: () => void;
}) {
  const db = useSQLiteContext();
  const [zones, setZones] = useState<Zone[]>([]);
  const [snapshot, setSnapshot] = useState<ZonePackage>();
  const [walk, setWalk] = useState<Awaited<ReturnType<typeof currentWalk>>>();
  const [pendingBuildings, setPendingBuildings] = useState<{ id: string; name: string; zoneId: string }[]>([]);
  const [selected, select] = useState<string>();
  const [label, setLabel] = useState('');
  const camera = useRef<CameraView>(null);
  const [cameraPermission, requestCamera] = useCameraPermissions();
  const [photoOpen, setPhotoOpen] = useState(false);
  const [cameraReady, setCameraReady] = useState(false);
  const [unitNumber, setUnitNumber] = useState('');
  const [unitEntrance, setUnitEntrance] = useState<string>();
  const [status, setStatus] = useState('');
  const [queuedCandidates, setQueuedCandidates] = useState<string[]>([]);
  const [taskId, selectTask] = useState<string>();
  const [consentUnit, setConsentUnit] = useState<string>();
  const [taskNote, setTaskNote] = useState('');
  const [queuedTasks, setQueuedTasks] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  async function reloadPending() {
    const pending = await readPendingOperations(db, deviceId);
    setQueuedTasks(pending.flatMap(op =>
      op.type === 'task.complete' && 'taskId' in op.payload ? [op.payload.taskId] : []));
    setQueuedCandidates(pending.flatMap(op =>
      (op.type === 'candidate.confirm' || op.type === 'candidate.reject') && 'structureId' in op.payload && op.payload.structureId
        ? [op.payload.structureId] : []));
    setPendingBuildings(pending.flatMap(operation => {
      const p = operation.payload;
      return operation.type === 'structure.create' && 'structureId' in p && 'pin' in p
        ? [{ id: p.structureId, zoneId: p.zoneId, name: p.landmarkName || 'Queued building' }] : [];
    }));
  }

  useEffect(() => {
    let active = true;
    readCachedZone(db, deviceId).then(zone => {
      if (active) setSnapshot(zone);
    }).catch(() => {
      if (active) setStatus('Could not read the downloaded zone.');
    });
    reloadPending().catch(() => {
      if (active) setStatus('Could not read the offline queue.');
    });
    return () => { active = false; };
  }, [db, deviceId]);

  useEffect(() => {
    if (!snapshot) return;
    let live = true;
    const refresh = () => currentWalk(db, deviceId, snapshot.zone.id).then(state => {
      if (live) setWalk(state);
    }).catch(() => {});
    void refresh();
    const timer = setInterval(() => void refresh(), 2500);
    return () => { live = false; clearInterval(timer); };
  }, [db, deviceId, snapshot?.zone.id]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      setStatus(error instanceof Error && !(error instanceof TypeError)
        ? error.message : 'Server unavailable. Check the connection and try again.');
    } finally {
      setBusy(false);
    }
  }

  async function showZones() {
    const { session } = await online();
    const response = await createDoorstepClient(origin).GET('/zones', {
      headers: { Authorization: 'Bearer ' + session.accessToken },
    });
    if (!response.data) throw new Error('Could not download the list of zones.');
    setZones(response.data);
    setStatus(response.data.length ? 'Choose a zone to download.' : 'No zones are available.');
  }

  async function chooseZone(zone: Zone) {
    const { session } = await online();
    setSnapshot(await downloadZone(createDoorstepClient(origin), db, session.accessToken, deviceId, zone.id));
    select(undefined);
    setZones([]);
    setWalk(undefined);
    setStatus('Zone ready for offline capture.');
  }

  async function locate(): Promise<Fix> {
    const permission = await Location.requestForegroundPermissionsAsync();
    if (!permission.granted) throw new Error('Allow location access in Android Settings to capture a pin.');
    const position = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High });
    if (position.coords.accuracy === null) throw new Error('Location accuracy is unavailable. Wait for a GPS fix.');
    const { latitude, longitude, accuracy } = position.coords;
    return { lat: latitude, lon: longitude, accuracyM: accuracy, capturedAt: new Date(position.timestamp).toISOString() };
  }

  async function captureBuilding() {
    if (!snapshot) return;
    const pin = await locate();
    if (!zoneContains(snapshot.zone.boundary, pin)) throw new Error('The GPS pin is outside this zone.');
    const structureId = randomUUID();
    await enqueueOperation(db, deviceId, {
      clientOpId: randomUUID(), type: 'structure.create', capturedAt: pin.capturedAt,
      payload: {
        structureId, zoneId: snapshot.zone.id, pin,
        material: 'unknown', landmarkName: label.trim() || null, photoMissing: true,
      },
    });
    await reloadPending();
    select(structureId);
    setLabel('');
    setStatus('Building saved on this device.');
    onSaved();
  }

  async function captureEntrance() {
    if (!selected || !snapshot) return;
    const location = await locate();
    if (!zoneContains(snapshot.zone.boundary, location)) throw new Error('The GPS pin is outside this zone.');
    const existing = snapshot?.structures.find(item => item.id === selected);
    const pending = await readPendingOperations(db, deviceId);
    const isPrimary = !existing?.entrances.some(entrance => entrance.isPrimary) && !pending.some(operation =>
      operation.type === 'entrance.upsert' && 'entranceId' in operation.payload &&
      operation.payload.structureId === selected && 'isPrimary' in operation.payload && operation.payload.isPrimary);
    await enqueueOperation(db, deviceId, {
      clientOpId: randomUUID(), type: 'entrance.upsert', capturedAt: location.capturedAt,
      payload: { entranceId: randomUUID(), structureId: selected, label: label.trim() || 'Entrance',
        location, isPrimary, photoMissing: true },
    });
    setLabel('');
    setStatus('Entrance saved on this device.');
    onSaved();
  }

  async function decideCandidate(structureId: string, reason?: 'no_building' | 'wrong_shape') {
    const capturedAt = new Date().toISOString();
    await enqueueOperation(db, deviceId, reason ? {
      clientOpId: randomUUID(), type: 'candidate.reject', capturedAt,
      payload: { structureId, reason },
    } : {
      clientOpId: randomUUID(), type: 'candidate.confirm', capturedAt,
      payload: { structureId, landmarkName: label.trim() || undefined, photoMissing: true },
    });
    setQueuedCandidates(previous => [...previous, structureId]);
    setLabel('');
    setStatus(reason ? 'Candidate rejection saved offline.' : 'Candidate confirmation saved offline.');
    onSaved();
  }

  async function captureUnit() {
    if (!selected) return;
    const number = Number(unitNumber);
    if (!/^\d+$/.test(unitNumber) || number < 1 || number > 999) {
      throw new Error('Enter a unit number between 1 and 999.');
    }
    await enqueueOperation(db, deviceId, {
      clientOpId: randomUUID(), type: 'unit.upsert', capturedAt: new Date().toISOString(),
      payload: {
        unitId: randomUUID(), structureId: selected, number,
        label: label.trim() || null, entranceId: unitEntrance ?? null,
      },
    });
    setUnitNumber('');
    setLabel('');
    setStatus('Unit saved on this device.');
    onSaved();
  }

  async function openPhoto() {
    if (!cameraPermission?.granted && !(await requestCamera()).granted) {
      throw new Error('Allow camera access in Android Settings to add a photo.');
    }
    setCameraReady(false);
    setPhotoOpen(true);
  }

  async function capturePhoto() {
    if (!selected || !camera.current) return;
    const picture = await camera.current.takePictureAsync({ exif: false, quality: 0.9 });
    if (!picture) throw new Error('The camera did not return a photo.');
    await queueBuildingPhoto(db, deviceId, selected, picture.uri);
    setPhotoOpen(false);
    setStatus('Photo saved on this device.');
    onSaved();
  }

  async function synchronize() {
    if (!snapshot) return;
    const { session } = await online();
    const result = await syncMapper(createDoorstepClient(origin), db, session.accessToken, deviceId, snapshot.zone.id);
    setSnapshot(result.zone);
    await reloadPending();
    setStatus(result.pendingConsents ? 'Consent is still queued. Retry when the vault is available.' : (result.pendingPhotos || result.deferred) ? 'Some records are still queued. Retry sync.' : result.flagged
      ? `${result.flagged} records need attention. Changes from the server are current.` : 'Queue and zone are current.');
    onSaved();
  }

  async function completeTask(task: Task, result: TaskResult) {
    await enqueueOperation(db, deviceId, {
      clientOpId: randomUUID(), type: 'task.complete', capturedAt: new Date().toISOString(),
      payload: { taskId: task.id, result, note: taskNote.trim() || undefined },
    });
    selectTask(undefined);
    setTaskNote('');
    await reloadPending();
    onSaved();
    setStatus('Verification saved. Sync to send it.');
  }

  const visibleTasks = snapshot?.tasks.filter(task => task.status === 'open' || task.status === 'assigned')
    .sort((a, b) => a.priority - b.priority) ?? [];
  const task = visibleTasks.find(item => item.id === taskId);

  async function showClaim(unitId: string) {
    const { session } = await online();
    const { data, error } = await createDoorstepClient(origin).POST('/units/{unitId}/claim-codes', {
      headers: { Authorization: 'Bearer ' + session.accessToken },
      params: { path: { unitId }, header: { 'Idempotency-Key': randomUUID() } },
    });
    if (!data) throw new MapperRequestError(error?.error?.code);
    Alert.alert('Claim code ' + data.claimCode, 'Give this one-time code to the resident. It expires at ' +
      new Date(data.expiresAt).toLocaleTimeString() + '.');
  }

  const registered = snapshot?.structures.find(building => building.id === selected && building.code);
  const buildings = snapshot ? [
    ...pendingBuildings.filter(item => item.zoneId === snapshot.zone.id),
    ...snapshot.structures.filter(item => item.status !== 'candidate').map(item =>
      ({ id: item.id, name: item.landmarkName || item.code || 'Building ' + item.id.slice(0, 6) })),
  ] : [];
  return (
    <View style={{ gap: 8 }}>
      <Button disabled={busy} title="Find zones" onPress={() => void run(showZones)} />
      {zones.map(zone => <Button key={zone.id} disabled={busy} title={zone.name}
        onPress={() => void run(() => chooseZone(zone))} />)}
      {snapshot && <>
        <Text>{snapshot.zone.name} Â· {snapshot.structures.length} buildings on this device</Text>
        <TextInput value={label} onChangeText={setLabel} maxLength={60} editable={!busy}
          accessibilityLabel="Building, entrance, or unit label" placeholder="Optional label" />
        <Button title="Capture building here" disabled={busy} onPress={() => void run(captureBuilding)} />
        {snapshot.structures.filter(item => item.status === 'candidate').map(candidate =>
          <View key={candidate.id} style={{ gap: 4 }}>
            <Text>{candidate.landmarkName || 'Candidate ' + candidate.id.slice(0, 6)}</Text>
            <Button title="Confirm this candidate" disabled={busy || queuedCandidates.includes(candidate.id)}
              onPress={() => void run(() => decideCandidate(candidate.id))} />
            <Button title="Reject Â· no building" disabled={busy || queuedCandidates.includes(candidate.id)}
              onPress={() => void run(() => decideCandidate(candidate.id, 'no_building'))} />
            <Button title="Reject Â· wrong shape" disabled={busy || queuedCandidates.includes(candidate.id)}
              onPress={() => void run(() => decideCandidate(candidate.id, 'wrong_shape'))} />
          </View>
        )}
        <Text>Select a building to add an entrance.</Text>
        {buildings.map(building => <Button key={building.id} disabled={busy}
          title={selected === building.id ? building.name + ' (selected)' : building.name}
          onPress={() => { select(building.id); setUnitEntrance(undefined); }} />)}
        <Button title="Capture entrance here" disabled={busy || !selected} onPress={() => void run(captureEntrance)} />
        {selected && <>
          <TextInput value={unitNumber} onChangeText={setUnitNumber} maxLength={3} editable={!busy}
            keyboardType="number-pad" accessibilityLabel="Unit number" placeholder="Unit number" />
          <Button title={unitEntrance ? 'Use the primary entrance' : 'Primary entrance selected'}
            onPress={() => setUnitEntrance(undefined)} />
          {snapshot.structures.find(building => building.id === selected)?.entrances.map(entrance =>
            <Button key={entrance.id}
              title={entrance.label + (unitEntrance === entrance.id ? ' (selected)' : '')}
              onPress={() => setUnitEntrance(entrance.id)} />
          )}
          {registered?.units.filter(unit => unit.status === 'active').map(unit => <View key={unit.id}>
            <Button title={'Issue a claim for unit ' + unit.number} disabled={busy} onPress={() => void run(() => showClaim(unit.id))} />
            <Button title={'Record consent for unit ' + unit.number} disabled={busy} onPress={() => setConsentUnit(unit.id)} />
          </View>)}
          <Button title="Save unit" disabled={busy || !unitNumber} onPress={() => void run(captureUnit)} />
        </>}
        {snapshot.structures.filter(building => building.id === selected).map(building =>
          <MapperRegistryDetails key={building.id + ':' + building.version} structure={building} busy={busy}
            services={(snapshot.serviceRecords ?? []).filter(row => row.structureId === building.id)}
            onQueue={operation => run(async () => {
              if (operation.type === 'structure.update' && 'fields' in operation.payload &&
                  !Object.keys(operation.payload.fields).length) return;
              await enqueueOperation(db, deviceId, operation);
              onSaved();
              setStatus('Registry edit queued. Sync to send it.');
            })} />)}
        {consentUnit && <ConsentCapture key={consentUnit} unitId={consentUnit} onClose={() => setConsentUnit(undefined)}
          onSave={async body => {
            await storeConsent(db, deviceId, randomUUID(), body);
            setConsentUnit(undefined);
            onSaved();
            setStatus('Consent saved for the vault. Sync to send it.');
          }} />}
        <Button title="Add building photo" disabled={busy || !selected || photoOpen} onPress={() => void run(openPhoto)} />
        {photoOpen && <>
          <Text>Photograph the exterior. Keep people, vehicle plates, and private interiors out of the frame.</Text>
          <CameraView ref={camera} facing="back" style={{ height: 240 }}
            onCameraReady={() => setCameraReady(true)} />
          <Button title="Take photo" disabled={busy || !cameraReady} onPress={() => void run(capturePhoto)} />
          <Button title="Close camera" disabled={busy} onPress={() => setPhotoOpen(false)} />
        </>}
        <Text>{walk?.running ? (walk.weak ? 'Recording walk Â· weak GPS' : 'Recording walk') :
          walk ? 'Interrupted walk saved on this device' : 'Walk recording'}</Text>
        {!walk?.running && <Button title={walk ? 'Resume walk' : 'Start walk'} disabled={busy}
          onPress={() => void run(async () => {
            await startWalk(db, deviceId, snapshot.zone.id);
            setWalk(await currentWalk(db, deviceId, snapshot.zone.id));
          })} />}
        {walk && <>
          <Button title={walk.running ? 'Finish walk' : 'Save incomplete walk'} disabled={busy}
            onPress={() => void run(async () => {
              await finishWalk(db, deviceId, snapshot.zone.id, false);
              setWalk(undefined);
              setStatus('Walk saved on this device.');
              onSaved();
            })} />
          <Button title="Discard walk" disabled={busy || walk.running}
            onPress={() => void run(async () => {
              await finishWalk(db, deviceId, snapshot.zone.id, true);
              setWalk(undefined);
              setStatus('Interrupted walk discarded.');
            })} />
        </>}
        {visibleTasks.length > 0 && <>
          <Text accessibilityRole="header">Verification tasks</Text>
          {visibleTasks.map(item => {
            const target = snapshot.structures.find(building => building.id === item.target.id);
            const targetName = target?.code || target?.landmarkName;
            const title = 'P' + item.priority + ' · ' + item.reason.replaceAll('_', ' ') +
              (targetName ? ' · ' + targetName : '') + (queuedTasks.includes(item.id) ? ' · queued' : '');
            return <Button key={item.id} disabled={busy || queuedTasks.includes(item.id)} title={title}
              onPress={() => { selectTask(item.id); setTaskNote(''); }} />;
          })}
        </>}
        {task && <>
          {task.warning ? <Text>This location changed. Refresh the zone or contact a reviewer.</Text> : <>
            <TextInput value={taskNote} onChangeText={setTaskNote} maxLength={1000}
              accessibilityLabel="Verification note" placeholder="Optional verification note" />
            <Button title="Verified unchanged" disabled={busy} onPress={() => void run(() => completeTask(task, 'verified_unchanged'))} />
            <Button title="Corrected" disabled={busy} onPress={() => void run(() => completeTask(task, 'corrected'))} />
            <Button title="Could not find" disabled={busy} onPress={() => void run(() => completeTask(task, 'not_found'))} />
            <Button title="Appears demolished" disabled={busy} onPress={() => void run(() => completeTask(task, 'demolished'))} />
            <Button title="Could not visit" disabled={busy} onPress={() => void run(() => completeTask(task, 'could_not_visit'))} />
          </>}
          <Button title="Close task" onPress={() => selectTask(undefined)} />
        </>}
        <Button title="Sync now" disabled={busy} onPress={() => void run(synchronize)} />
      </>}
      {!!status && <Text accessibilityLiveRegion="polite">{status}</Text>}
    </View>
  );
}
