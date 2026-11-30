import {useEffect, useState} from "react";
import {api, type Analytics} from "../api";
import {errorText, type ErrorText} from "../api/errorText";

// GET /analytics, loaded each time the page opens (the counts change after every sync).
export function useAnalytics(): {data: Analytics | null; error: ErrorText | null; retry: () => void} {
    const [data, setData] = useState<Analytics | null>(null);
    const [error, setError] = useState<ErrorText | null>(null);
    // Bumped by retry(), to ask again.
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        let cancelled = false;
        setError(null);
        api.getAnalytics()
            .then((a) => {
                if (!cancelled) setData(a);
            })
            .catch((err: unknown) => {
                if (!cancelled) setError(errorText(err, "the overview"));
            });
        return () => {
            cancelled = true;
        };
    }, [attempt]);

    return {data, error, retry: () => setAttempt((n) => n + 1)};
}
