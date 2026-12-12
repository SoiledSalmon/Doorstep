import { useState } from 'react';
import { Button, Text, TextInput, View } from 'react-native';
import type { components } from '@doorstep/shared/api-types';

type Capture = components['schemas']['ConsentCaptureRequest'];
type Scope = Capture['scopes'][number];

export function ConsentCapture({ unitId, onSave, onClose }: {
  unitId: string; onSave: (body: Capture) => Promise<void>; onClose: () => void;
}) {
  const [values, setValues] = useState<Partial<Record<Scope, string>>>({});
  const [scopes, setScopes] = useState<Scope[]>([]);
  const [method, setMethod] = useState<Capture['method']>('in_person_verbal');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');

  async function save() {
    const persona: Capture['persona'] = Object.fromEntries(scopes.map(scope => [scope, values[scope]?.trim()]));
    if (!scopes.length || scopes.some(scope => !persona[scope])) return;
    setBusy(true);
    try {
      await onSave({ unitId, method, scopes, persona, capturedAt: new Date().toISOString() });
    } catch {
      setStatus('Could not save consent on this device. Confirm the permissions and try again.');
    } finally {
      setBusy(false);
    }
  }

  return <View style={{ gap: 8 }}>
    <Text accessibilityRole="header">Record consent for dispatch use</Text>
    <Text>Ask the resident which details Doorstep dispatch can view. Record only the fields they agree to share.</Text>
    {(['name', 'phone', 'notes'] as const).map(scope => <View key={scope}>
      <Button disabled={busy} title={(scopes.includes(scope) ? 'Granted · ' : 'Grant · ') + scope}
        onPress={() => {
          if (scopes.includes(scope)) {
            setScopes(current => current.filter(item => item !== scope));
            setValues(current => ({ ...current, [scope]: '' }));
          } else setScopes(current => [...current, scope]);
        }} />
      {scopes.includes(scope) && <TextInput accessibilityLabel={scope} value={values[scope] ?? ''}
        editable={!busy} maxLength={scope === 'name' ? 80 : scope === 'phone' ? 20 : 500}
        keyboardType={scope === 'phone' ? 'phone-pad' : 'default'} multiline={scope === 'notes'}
        onChangeText={value => setValues(current => ({ ...current, [scope]: value }))} />}
    </View>)}
    <Button disabled={busy} title={method === 'in_person_verbal' ? 'Method · in-person verbal' : 'Method · in-person written'}
      onPress={() => setMethod(current => current === 'in_person_verbal' ? 'in_person_written' : 'in_person_verbal')} />
    <Button disabled={busy || !scopes.length || scopes.some(scope => !values[scope]?.trim())}
      title="Save agreed scopes" onPress={() => void save()} />
    <Button disabled={busy} title="Cancel consent capture" onPress={onClose} />
    {status && <Text accessibilityLiveRegion="polite">{status}</Text>}
  </View>;
}
