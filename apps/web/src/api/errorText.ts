import {ApiError, NetworkError, NotFoundError} from "./types";

// What to tell the user about a failed request, instead of the technical message.
export interface ErrorText {
    title: string;
    detail: string;
    // Worth trying the same request again (not for "not found" or a bad request).
    canRetry: boolean;
}

export function errorText(err: unknown, what: string): ErrorText {
    if (err instanceof NetworkError || (err instanceof TypeError && /fetch/i.test(err.message))) {
        return {
            title: `Couldn't load ${what}`,
            detail: "The server is not answering. Check your connection and try again.",
            canRetry: true,
        };
    }
    if (err instanceof NotFoundError) {
        return {title: `Couldn't find ${what}`, detail: "It may have been removed or merged into another profile.", canRetry: false};
    }
    if (err instanceof ApiError && err.status >= 500) {
        return {
            title: `Couldn't load ${what}`,
            detail: "The server ran into a problem. Try again in a moment.",
            canRetry: true,
        };
    }
    if (err instanceof ApiError && err.status === 400) {
        return {title: `Couldn't load ${what}`, detail: "The server didn't accept this search. Remove a few filters and search again.", canRetry: false};
    }
    return {title: `Couldn't load ${what}`, detail: "Something went wrong on the way. Try again.", canRetry: true};
}
