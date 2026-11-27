// Async results can be applied only to the account that started the operation.
export function isCurrentAccount(
  currentOwner: string | null, currentEpoch: number,
  expectedOwner: string | null, expectedEpoch: number,
): boolean {
  return currentOwner === expectedOwner && currentEpoch === expectedEpoch;
}
