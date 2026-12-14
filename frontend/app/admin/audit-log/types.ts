export interface AuditFilters {
  readonly action: string;
  readonly targetType: string;
  readonly actor: string;
  readonly targetId: string;
  readonly dateFrom: string;
  readonly dateTo: string;
  readonly page: number;
}
