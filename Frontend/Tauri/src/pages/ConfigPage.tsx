import { useCallback, useEffect, useState } from "react";
import { JsonEditor } from "../components/JsonEditor";
import type { ConfigName } from "../types";
import { useRuntime } from "../state/RuntimeContext";

interface ConfigPageProps {
  configName: ConfigName;
  title: string;
}

export function ConfigPage({ configName, title }: ConfigPageProps) {
  const { actions } = useRuntime();
  const [loading, setLoading] = useState(false);
  const [value, setValue] = useState<Record<string, unknown> | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    const data = await actions.loadConfigFile(configName);
    setValue(data);
    setLoading(false);
  }, [actions, configName]);

  const save = useCallback(
    async (next: Record<string, unknown>) => {
      const result = await actions.saveConfigFile(configName, next);
      if (!result.ok) {
        throw new Error(result.message || "Save failed");
      }
      setValue(next);
    },
    [actions, configName],
  );

  useEffect(() => {
    void reload();
  }, [reload]);

  return <JsonEditor title={title} value={value} loading={loading} onReload={reload} onSave={save} />;
}

