import { auth } from '@/auth';
import { redirect } from 'next/navigation';
import { fetchMCPApiKeys, fetchUserProfile } from '@/app/actions/user';
import { SettingsForm } from '@/components/settings';
import { getMcpEndpoint } from '@/lib/mcp';

export default async function SettingsPage() {
  const session = await auth();
  // Signed out: the home page opens sign-in, then comes back here.
  if (!session?.user) redirect('/?auth=required&callbackUrl=%2Fsettings');

  const [profile, mcpKeys] = await Promise.all([
    fetchUserProfile('/?auth=required'),
    fetchMCPApiKeys(),
  ]);
  if (!profile) {
    return (
      <div className="bg-canvas flex min-h-screen items-center justify-center">
        <p className="text-foreground-secondary">Failed to load profile. Please try again.</p>
      </div>
    );
  }

  return (
    <SettingsForm
      profile={profile}
      mcpKeys={mcpKeys}
      mcpEndpoint={getMcpEndpoint(process.env.MCP_PUBLIC_URL)}
    />
  );
}
