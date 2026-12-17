import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Linking, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import * as SecureStore from 'expo-secure-store';
import { CryptoDigestAlgorithm, digestStringAsync, randomUUID } from 'expo-crypto';
import type { components } from '@doorstep/shared/api-types';
import { databaseName } from './walk-recording';
import { MapperWorkspace } from './MapperWorkspace';
import { ResidentWorkspace } from './ResidentWorkspace';
import { MapperRequestError, refreshMapper } from './mapper-sync';
import { SQLiteProvider, useSQLiteContext } from 'expo-sqlite';
import { createDoorstepClient } from '@doorstep/shared/api';
import { messageForError } from '@doorstep/shared/errors';
import { initializeDatabase, countPending } from './storage/database';
import { serverOrigin } from './server';

type Session = components['schemas']['Session'];
type Enrollment = { origin: string; session: Session; deviceId: string };

const savedServerKey = 'doorstep.server';
const sessionKey = 'doorstep.staff-session';
const mockOrigin = process.env.EXPO_PUBLIC_API_ORIGIN ?? (__DEV__ ? 'http://10.0.2.2:4010' : '');

function Doorstep() {
  const db = useSQLiteContext();
  const [mode, setMode] = useState<'Mapper' | 'Resident'>('Mapper');
  const [origin, setOrigin] = useState(mockOrigin);
  const [address, setAddress] = useState('');
  const [status, setStatus] = useState('Enter or scan your server address.');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [enrollment, setEnrollment] = useState<Enrollment>();
  const [pending, setPending] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [scannedClaim, setScannedClaim] = useState<string>();
  const [permission, requestPermission] = useCameraPermissions();
  const checkingAddress = useRef(false);
  const addressCheck = useRef<AbortController>(undefined);
  const scanConsumed = useRef(false);
  const [checking, setChecking] = useState(false);

  async function acceptServer(input: string) {
    if (checkingAddress.current) return;
    checkingAddress.current = true;
    setChecking(true);
    let selected: string | undefined;
    const controller = new AbortController();
    addressCheck.current = controller;
    const timeout = setTimeout(() => controller.abort(), 5000);
    try {
      const url = new URL(input.trim());
      const claim = url.protocol === 'doorstep:' && url.hostname === 'claim';
      const claimCode = claim ? url.searchParams.get('c') : undefined;
      if (claim && !/^\d{6}$/.test(claimCode ?? '')) throw new Error('Invalid claim');
      selected = serverOrigin(claim ? (url.searchParams.get('s') ?? '') : input);
      const { data } = await createDoorstepClient(selected).GET('/config', { signal: controller.signal });
      if (controller.signal.aborted) throw new Error();
      if (!data || typeof data.testDispatchNumber !== 'string' || !Array.isArray(data.emergencyNumberDenyList)) throw new Error();
      await SecureStore.setItemAsync(savedServerKey, selected);
      setOrigin(selected);
      setStatus('Connected to Doorstep.');
      if (claimCode) {
        setScannedClaim(claimCode);
        setMode('Resident');
      }
      setScanning(false);
    } catch {
      if (addressCheck.current === controller) setStatus(selected ? 'Could not connect to Doorstep. Check the address and your USB or Wi-Fi connection.' :
        'Enter a valid Doorstep server address.');
    } finally {
      clearTimeout(timeout);
      addressCheck.current = undefined;
      checkingAddress.current = false;
      setChecking(false);
    }
  }

  useEffect(() => {
    const receiveUrl = (url: string | null) => {
      if (url && (url.startsWith('doorstep://server?') || url.startsWith('doorstep://claim?'))) void acceptServer(url);
    };
    void Linking.getInitialURL().then(async url => {
      if (url && (url.startsWith('doorstep://server?') || url.startsWith('doorstep://claim?'))) {
        const saved = await SecureStore.getItemAsync(savedServerKey);
        if (saved) setOrigin(saved);
        await acceptServer(url);
        return;
      }
      const saved = await SecureStore.getItemAsync(savedServerKey);
      if (saved) setOrigin(saved);
    }).catch(() => setStatus('Could not load your saved server address.'));
    const subscription = Linking.addEventListener('url', ({ url }) => receiveUrl(url));
    return () => subscription.remove();
  }, []);

  useEffect(() => {
    updatePending();
  }, [db]);

  useEffect(() => {
    if (!origin) return;
    const controller = new AbortController();
    setAddress(origin);
    setStatus('Checking server…');
    setEnrollment(undefined);
    SecureStore.getItemAsync(sessionKey).then(raw => {
      if (raw && !controller.signal.aborted) {
        const saved = JSON.parse(raw);
        if (saved.origin === origin && saved.deviceId) setEnrollment(saved);
      }
    }).catch(() => setStatus('Could not load the saved session.'));
    createDoorstepClient(origin).GET('/health', { signal: controller.signal }).then(({ data }) => {
      if (!controller.signal.aborted) {
        setStatus(data ? 'Connected to Doorstep.' : 'Server unavailable. Check or rescan the address.');
      }
    }).catch(() => {
      if (!controller.signal.aborted) setStatus('Server unavailable. Check or rescan the address.');
    });
    return () => controller.abort();
  }, [origin]);

  function updatePending() {
    countPending(db).then(setPending).catch(() => setStatus('Could not read the local queues.'));
  }

  async function persist(value: Enrollment) {
    await SecureStore.setItemAsync(sessionKey, JSON.stringify(value));
    setEnrollment(value);
  }

  async function online() {
    if (!enrollment || enrollment.origin !== origin) throw new Error('Sign in before connecting.');
    try {
      const session = await refreshMapper(createDoorstepClient(origin), enrollment.session);
      if (session !== enrollment.session) await persist({ ...enrollment, session });
      return { session, deviceId: enrollment.deviceId };
    } catch (error) {
      if (error instanceof MapperRequestError && ['REFRESH_EXPIRED', 'ACCOUNT_DISABLED'].includes(error.code ?? '')) {
        await SecureStore.deleteItemAsync(sessionKey);
        setEnrollment(undefined);
        setStatus(error.message);
      }
      throw error;
    }
  }

  async function signIn() {
    setBusy(true);
    try {
      const api = createDoorstepClient(origin);
      const { data: session, error } = await api.POST('/auth/login', {
        body: { username: username.trim(), password },
      });
      if (!session) {
        setStatus(messageForError(error?.error?.code));
        return;
      }
      if (!['mapper', 'admin'].includes(session.account.role)) {
        setStatus(messageForError('FORBIDDEN_ROLE'));
        return;
      }
      const key = 'doorstep.device.' + await digestStringAsync(
        CryptoDigestAlgorithm.SHA256, JSON.stringify([origin, session.account.id]),
      );
      const saved = await SecureStore.getItemAsync(key);
      const deviceId = saved ?? randomUUID();
      if (!saved) await SecureStore.setItemAsync(key, deviceId);
      const registration = await api.POST('/devices', {
        headers: { Authorization: 'Bearer ' + session.accessToken },
        body: { deviceId, label: 'Doorstep Android' },
      });
      if (!registration.data || registration.data.status === 'revoked') {
        setStatus(messageForError(registration.data?.status === 'revoked' ? 'DEVICE_REVOKED' : registration.error?.error?.code));
        return;
      }
      await persist({ origin, session, deviceId });
      setStatus('Signed in.');
    } catch {
      setStatus('Could not sign in. Check the connection and retry.');
    } finally {
      setPassword('');
      setBusy(false);
    }
  }

  async function signOut() {
    try {
      const clear = async () => {
        try {
          await SecureStore.deleteItemAsync(sessionKey);
          setEnrollment(undefined);
          setStatus('Signed out.');
        } catch {
          setStatus('Could not clear the saved session.');
        }
      };
      const total = await countPending(db);
      if (total) Alert.alert(`\${total} unsynced items`, 'Your queue will stay on this device. Sign in again to send it.', [
        { text: 'Keep working', style: 'cancel' },
        { text: 'Sign out', onPress: () => void clear() },
      ]);
      else await clear();
    } catch {
      setStatus('Could not check the offline queue.');
    }
  }

  async function openScanner() {
    if (permission?.granted || (await requestPermission()).granted) {
      scanConsumed.current = false;
      setScanning(true);
    } else {
      setStatus('Camera permission is required to scan. You can enter the address instead.');
    }
  }

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Text accessibilityRole="header">Doorstep · {mode}</Text>
      <Text accessibilityLiveRegion="polite">{status}</Text>
      {checking && <Text>Checking server address…</Text>}
      {pending !== undefined && <Text>{pending} items not synced</Text>}
      <Button title="Mapper" onPress={() => setMode('Mapper')} />
      <Button title="Resident" onPress={() => setMode('Resident')} />
      <TextInput accessibilityLabel="Server address" value={address} onChangeText={setAddress}
        autoCapitalize="none" autoCorrect={false} placeholder="Server address" style={styles.input} />
      <Button title="Save server address" disabled={busy || checking || !address.trim()} onPress={() => void acceptServer(address)} />
      <Button title={scanning ? 'Close scanner' : mode === 'Resident' ? 'Scan server or claim QR' : 'Scan server QR'}
        onPress={() => {
          if (!scanning) { void openScanner(); return; }
          addressCheck.current?.abort();
          addressCheck.current = undefined;
          setScanning(false);
        }} />
      {scanning && <CameraView style={styles.camera} barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
        onBarcodeScanned={({ data }) => {
          if (scanConsumed.current || checkingAddress.current) return;
          scanConsumed.current = true;
          void acceptServer(data);
        }} />}
      {scanning && scanConsumed.current && !checking && <Button title="Scan again"
        onPress={() => { scanConsumed.current = false; setStatus('Point the camera at a Doorstep QR.'); }} />}
      {mode === 'Resident' && origin && !scanning && <ResidentWorkspace key={origin} origin={origin} scannedClaim={scannedClaim} />}
      {mode === 'Mapper' && (enrollment && enrollment.origin === origin ? <View style={styles.form}>
        <Text>Signed in as {enrollment.session.account.username}</Text>
        {!scanning && <MapperWorkspace key={enrollment.deviceId} origin={origin} deviceId={enrollment.deviceId}
          online={online} onSaved={updatePending} />}
        <Button title="Sign out" onPress={() => void signOut()} />
      </View> : <View style={styles.form}>
        <TextInput accessibilityLabel="Username" value={username} onChangeText={setUsername}
          placeholder="Username" autoCapitalize="none" style={styles.input} />
        <TextInput accessibilityLabel="Password" value={password} onChangeText={setPassword}
          placeholder="Password" secureTextEntry style={styles.input} />
        <Button title="Sign in" disabled={busy || !origin || !username.trim() || !password} onPress={() => void signIn()} />
      </View>)}
    </ScrollView>
  );
}

export default function App() {
  return (
    <SQLiteProvider databaseName={databaseName} onInit={initializeDatabase}>
      <Doorstep />
    </SQLiteProvider>
  );
}

const styles = StyleSheet.create({
  container: { flexGrow: 1, justifyContent: 'center', padding: 24, gap: 12 },
  input: { borderWidth: 1, borderColor: '#777', borderRadius: 6, padding: 10 },
  form: { gap: 12 },
  camera: { height: 240 },
});
