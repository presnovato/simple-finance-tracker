export interface HistoryCreateClaim {
  handledRequest: number
  open: boolean
}

/**
 * Decides whether a History mount/render should open the create sheet.
 * `pendingCreate` carries a request made before the lazy History chunk mounted.
 * The handled counter is always synced to the latest request so a later remount
 * with the same `createRequest` does not reopen the sheet.
 */
export function claimHistoryCreateRequest(
  handledRequest: number,
  createRequest: number,
  pendingCreate: boolean,
): HistoryCreateClaim {
  if (pendingCreate || handledRequest !== createRequest) {
    return { handledRequest: createRequest, open: true }
  }
  return { handledRequest, open: false }
}
