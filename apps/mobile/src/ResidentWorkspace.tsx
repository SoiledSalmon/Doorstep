import { useEffect, useState } from 'react';
import { Alert, Button, Linking, Text, TextInput, View } from 'react-native';
import { CryptoDigestAlgorithm, digestStringAsync, randomUUID } from 'expo-crypto';
import * as SecureStore from 'expo-secure-store';
import * as Speech from 'expo-speech';
import * as Location from 'expo-location';
import { isAllowedTestNumber } from '@doorstep/shared/test-number';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import type { components } from '@doorstep/shared/api-types';

type Binding = components['schemas']['ResidentBinding'];
type Saved = { deviceId: string; token?: string; bindings: Binding[] };
type ClaimIntent = { fingerprint: string; key: string };
type SosIntent = { key: string; bindingId: string; pressedAt: string; position?: components['schemas']['Fix'] };
type Consent = components['schemas']['ConsentSummary'];
type Config = components['schemas']['ClientConfig'];
type ReportIntent = { key: string; body: components['schemas']['GrievanceInput'] };

export function ResidentWorkspace({ origin, scannedClaim }: { origin: string; scannedClaim?: string }) {
  const [storageKey, setStorageKey] = useState('');
  const [saved, setSaved] = useState<Saved>();
  const [code, setCode] = useState(scannedClaim || '');
  const [selected, select] = useState<string>();
  const [pending, setPending] = useState<SosIntent>();
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [config, setConfig] = useState<Config>();
  const [scopes, setScopes] = useState<Consent[]>();
  const [reportOpen, showReport] = useState(false);
  const [reportText, setReportText] = useState('');
  const [queuedReport, setQueuedReport] = useState<ReportIntent>();
  const testNumber = isAllowedTestNumber(config?.testDispatchNumber, config?.emergencyNumberDenyList ?? [])
    ? config?.testDispatchNumber.replace(/[\s-]/g, '') : undefined;
  const active = saved?.bindings.filter(binding => binding.status === 'active') ?? [];
  const binding = active.find(item => item.id === selected) ?? active[0];
  const api = createDoorstepClient(origin);

  useEffect(() => {
    let stopped = false;
    async function load() {
      const key = 'doorstep.resident.' + await digestStringAsync(CryptoDigestAlgorithm.SHA256, origin);
      const raw = await SecureStore.getItemAsync(key);
      const storedIntent = await SecureStore.getItemAsync(key + '.sos');
      if (stopped) return;
      setSaved(raw ? JSON.parse(raw) : { deviceId: randomUUID(), bindings: [] });
      setStorageKey(key);
      if (storedIntent) setPending(JSON.parse(storedIntent));
      const cachedConfig = await SecureStore.getItemAsync(key + '.config');
      const storedReport = await SecureStore.getItemAsync(key + '.report');
      if (stopped) return;
      if (cachedConfig) setConfig(JSON.parse(cachedConfig));
      if (storedReport) setQueuedReport(JSON.parse(storedReport));
      try {
        const { data } = await api.GET('/config');
        if (data && !stopped) {
          setConfig(data);
          await SecureStore.setItemAsync(key + '.config', JSON.stringify(data));
        }
      } catch { /* keep the previously verified test number available offline */ }
    }
    load().catch(() => {
      if (!stopped) setStatus('Could not open the saved resident profile.');
    });
    return () => { stopped = true; };
  }, [origin]);

  useEffect(() => {
    if (scannedClaim) setCode(scannedClaim);
  }, [scannedClaim]);

  async function store(value: Saved) {
    await SecureStore.setItemAsync(storageKey, JSON.stringify(value));
    setSaved(value);
  }

  async function work(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setStatus('');
    try {
      await action();
    } catch {
      setStatus('The server could not confirm the request. Check the connection and retry.');
    } finally {
      setBusy(false);
    }
  }

  async function claim() {
    if (!saved || !/^\d{6}$/.test(code)) return;
    await store(saved);
    const fingerprint = await digestStringAsync(CryptoDigestAlgorithm.SHA256, code);
    const raw = await SecureStore.getItemAsync(storageKey + '.claim');
    const previous: ClaimIntent | undefined = raw ? JSON.parse(raw) : undefined;
    const intent = previous?.fingerprint === fingerprint ? previous : { fingerprint, key: randomUUID() };
    await SecureStore.setItemAsync(storageKey + '.claim', JSON.stringify(intent));
    const { data, error } = await api.POST('/residents/claims', {
      headers: saved.token ? { Authorization: 'Bearer ' + saved.token } : undefined,
      params: { header: { 'Idempotency-Key': intent.key } },
      body: { claimCode: code, deviceId: saved.deviceId },
    });
    if (!data) {
      setStatus(messageForError(error?.error?.code));
      return;
    }
    await store({ ...saved, token: data.deviceToken,
      bindings: [...saved.bindings.filter(item => item.id !== data.binding.id), data.binding] });
    await SecureStore.deleteItemAsync(storageKey + '.claim');
    select(data.binding.id);
    setCode('');
    setStatus('Unit linked to this device.');
  }

  async function refresh() {
    if (!saved?.token) return;
    const { data, error } = await api.GET('/residents/me', { headers: { Authorization: 'Bearer ' + saved.token } });
    if (data) await store({ ...saved, bindings: data.bindings });
    else setStatus(messageForError(error?.error?.code));
  }

  async function lastKnownPosition() {
    try {
      if (!(await Location.getForegroundPermissionsAsync()).granted) return;
      const hint = await Location.getLastKnownPositionAsync({ maxAge: 30000, requiredAccuracy: 35 });
      if (!hint || hint.coords.accuracy === null) return;
      return { lat: hint.coords.latitude, lon: hint.coords.longitude, accuracyM: hint.coords.accuracy,
        capturedAt: new Date(hint.timestamp).toISOString() };
    } catch { return undefined; }
  }

  async function loadConsents() {
    if (!saved?.token) return;
    const { data, error } = await api.GET('/residents/me/consents', { headers: { Authorization: 'Bearer ' + saved.token } });
    if (data) setScopes(data);
    else setStatus(messageForError(error?.error?.code));
  }

  async function withdraw(scope: Consent) {
    if (!saved?.token) return;
    const { data, error } = await api.POST('/residents/me/consents/withdrawals', {
      headers: { Authorization: 'Bearer ' + saved.token }, params: { header: { 'Idempotency-Key': randomUUID() } },
      body: { personaRef: scope.personaRef, scopes: [scope.scope], deleteIdentity: false },
    });
    if (data) {
      await loadConsents();
      setStatus('Consent withdrawn.');
    } else setStatus(messageForError(error?.error?.code));
  }

  async function sendReport(unitId?: string) {
    if (!saved?.token) return;
    const intent = queuedReport ?? { key: randomUUID(), body: {
      category: 'wrong_location' as const, target: { unitId }, text: reportText.trim() || undefined,
    } };
    await SecureStore.setItemAsync(storageKey + '.report', JSON.stringify(intent));
    setQueuedReport(intent);
    const { data, error } = await api.POST('/grievances', {
      headers: { Authorization: 'Bearer ' + saved.token }, params: { header: { 'Idempotency-Key': intent.key } }, body: intent.body,
    });
    if (data) {
      await SecureStore.deleteItemAsync(storageKey + '.report');
      setQueuedReport(undefined);
      setReportText('');
      showReport(false);
      setStatus('Report received.');
    } else setStatus(messageForError(error?.error?.code));
  }

  async function send(unitId: string) {
    if (!saved?.token) return;
    const intent = pending ?? { key: randomUUID(), bindingId: unitId, pressedAt: new Date().toISOString(), position: await lastKnownPosition() };
    await SecureStore.setItemAsync(storageKey + '.sos', JSON.stringify(intent));
    setPending(intent);
    const { data, error } = await api.POST('/sos', {
      headers: { Authorization: 'Bearer ' + saved.token },
      params: { header: { 'Idempotency-Key': intent.key } },
      body: { bindingId: intent.bindingId, pressedAt: intent.pressedAt, position: intent.position },
    });
    if (data || error?.error?.code === 'BINDING_REVOKED') {
      await SecureStore.deleteItemAsync(storageKey + '.sos');
      setPending(undefined);
    }
    if (data) setStatus(data.alreadyOpen ? 'Doorstep already has an open SOS for this unit.' : 'Doorstep received your SOS.');
    else setStatus(messageForError(error?.error?.code));
  }

  async function unbind(unit: Binding) {
    if (!saved?.token) return;
    const { response, error } = await api.DELETE('/residents/me/bindings/{bindingId}', {
      headers: { Authorization: 'Bearer ' + saved.token }, params: { path: { bindingId: unit.id } },
    });
    if (!response.ok) {
      setStatus(messageForError(error?.error?.code));
      return;
    }
    await store({ ...saved, bindings: saved.bindings.filter(item => item.id !== unit.id) });
    if (pending?.bindingId === unit.id) {
      await SecureStore.deleteItemAsync(storageKey + '.sos');
      setPending(undefined);
    }
    setStatus('Unit unlinked from this device.');
  }

  return (
    <View style={{ gap: 8 }}>
      {active.length > 1 && active.map(item => <Button key={item.id} title={item.code + ' · Unit ' + item.unitNumber}
        disabled={busy || Boolean(pending)} onPress={() => select(item.id)} />)}
      {binding && <>
        <Text accessibilityRole="header">{binding.code} · Unit {binding.unitNumber}</Text>
        {binding.registeredLocationRetired && <Text>Ask a mapper to verify this registered location.</Text>}
        <Button title="Read building code aloud" onPress={() => Speech.speak(binding.spokenForm)} />
        <Button title={pending ? 'Retry pending SOS' : 'Send SOS to Doorstep'} disabled={busy}
          onPress={() => pending ? void work(() => send(pending.bindingId)) : Alert.alert(
            'Send SOS for unit ' + binding.unitNumber + '?', 'This sends your registered unit to Doorstep dispatch.',
            [{ text: 'Cancel', style: 'cancel' }, { text: 'Send SOS', onPress: () => void work(() => send(binding.id)) }],
          )} />
        {pending && testNumber && <>
          <Button title="Open test dispatch dialer" onPress={() => void work(() => Linking.openURL('tel:' + testNumber))} />
          <Button title="Open test dispatch SMS" onPress={() => void work(() => Linking.openURL('sms:' + testNumber +
            '?body=' + encodeURIComponent('Doorstep test SOS for ' + binding.code + ' unit ' + binding.unitNumber)))} />
        </>}
        <Button title="Check consent scopes" disabled={busy} onPress={() => void work(loadConsents)} />
        {scopes && !scopes.length && <Text>No active consent scopes.</Text>}
        {scopes?.map(scope => <Button disabled={busy} key={scope.consentId} title={'Withdraw ' + scope.scope}
          onPress={() => Alert.alert('Withdraw consent for ' + scope.scope + '?',
            'Dispatch will lose access to this field.',
            [{ text: 'Cancel', style: 'cancel' }, { text: 'Withdraw', onPress: () => void work(() => withdraw(scope)) }])} />)}
        <Button disabled={busy} title={reportOpen ? 'Close report' : 'Report a location problem'}
          onPress={() => showReport(value => !value)} />
        {(reportOpen || queuedReport) && <>
          {!queuedReport && <TextInput accessibilityLabel="Location problem" value={reportText} onChangeText={setReportText}
            maxLength={1000} multiline placeholder="Keep names and phone numbers out of this report" />}
          <Button disabled={busy} title={queuedReport ? 'Retry report' : 'Send location report'}
            onPress={() => void work(() => sendReport(binding.unitId))} />
        </>}
        <Button title="Unlink this unit" disabled={busy} onPress={() => Alert.alert(
          'Unlink unit ' + binding.unitNumber + '?', 'This removes the location from this device.',
          [{ text: 'Cancel', style: 'cancel' }, { text: 'Unlink', onPress: () => void work(() => unbind(binding)) }],
        )} />
      </>}
      {pending && !binding && <Button title="Retry pending SOS" disabled={busy} onPress={() => void work(() => send(pending.bindingId))} />}
      {saved?.token && <Button title="Refresh linked units" disabled={busy} onPress={() => void work(refresh)} />}
      <TextInput accessibilityLabel="Six-digit claim code" value={code} onChangeText={setCode}
        keyboardType="number-pad" maxLength={6} placeholder="Six-digit claim code" />
      <Button title="Link a unit" disabled={busy || !storageKey || !/^\d{6}$/.test(code)} onPress={() => void work(claim)} />
      {!!status && <Text accessibilityLiveRegion="polite">{status}</Text>}
    </View>
  );
}
