export interface PanelProps {
  publicId: string;
  /**
   * Handles errors that end the whole store view (401 session lost, 404 not a member).
   * Returns true when handled, so the panel shows nothing itself.
   */
  onAccessError: (e: unknown) => boolean;
}
