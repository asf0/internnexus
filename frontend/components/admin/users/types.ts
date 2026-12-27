export interface CurrentAdminInfo {
  id: string;
  role: 'admin' | 'super_admin';
}

export function getAdminRoleBadgeVariant(role: string): 'purple' | 'danger' {
  return role === 'super_admin' ? 'danger' : 'purple';
}
