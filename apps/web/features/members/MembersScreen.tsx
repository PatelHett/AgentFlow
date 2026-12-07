"use client";

import { Copy, MailPlus, Trash2, UserMinus, Users } from "lucide-react";
import { useEffect, useState, type SyntheticEvent } from "react";

import { roleLabel } from "@/components/app-sidebar";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SkeletonList } from "@/components/ui/skeleton";
import { TBody, THead, Table, Td, Th, Tr } from "@/components/ui/table";

import {
  MembersApiError,
  membersApi,
  type CreatedInvitation,
  type Invitation,
  type InviteRole,
  type Member,
  type MembersApi,
} from "./api";

export interface MembersScreenProps {
  organizationId: string;
  /** The signed-in user's role in this organization. */
  role: string;
  userId: string;
  api?: MembersApi;
  /** The site origin the invite link starts with; defaults to the current page's origin. */
  origin?: string;
}

const MANAGERS = new Set(["owner", "admin"]);
const ALL_ROLES = ["owner", "admin", "editor", "viewer"] as const;
/** What an Admin may touch: Admins and Owners are managed by an Owner only. */
const ADMIN_MANAGED = new Set(["editor", "viewer"]);

/** A refusal from the API, in plain language. */
export function describeMembersError(error: unknown): string {
  if (!(error instanceof MembersApiError)) return "Something went wrong. Try again.";
  if (error.code === "last_owner")
    return "An organization must keep at least one Owner. Make someone else an Owner first.";
  if (error.code === "already_member") return "That person is already a member.";
  switch (error.status) {
    case 403:
      return "Only an Owner can change Admins or Owners, or grant the Admin role.";
    case 404:
      return "That person is no longer in the organization. The list has been refreshed.";
    case 409:
      return "That change conflicts with the organization's current state. Refresh and try again.";
    case 422:
      return "Check the email address and try again.";
    default:
      return "Something went wrong. Try again.";
  }
}

const date = (iso: string) => {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? "" : parsed.toISOString().slice(0, 10);
};

const nameOf = (member: Member) => member.display_name || member.email;

type Pending =
  { kind: "role"; member: Member; role: string } | { kind: "remove"; member: Member } | null;

export function MembersScreen({
  organizationId,
  role,
  userId,
  api = membersApi,
  origin,
}: MembersScreenProps) {
  const canManage = MANAGERS.has(role);
  const isOwner = role === "owner";
  const [members, setMembers] = useState<Member[] | null>(null);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [loadError, setLoadError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const live = { cancelled: false };
    void (async () => {
      try {
        const [loadedMembers, loadedInvitations] = await Promise.all([
          api.listMembers(organizationId),
          canManage ? api.listInvitations(organizationId) : Promise.resolve([]),
        ]);
        if (live.cancelled) return;
        setMembers(loadedMembers);
        setInvitations(loadedInvitations);
        setLoadError(false);
      } catch {
        if (!live.cancelled) setLoadError(true);
      }
    })();
    return () => {
      live.cancelled = true;
    };
  }, [api, organizationId, canManage, attempt]);

  const reload = () => {
    setLoadError(false);
    setMembers(null);
    setAttempt((n) => n + 1);
  };

  // An Owner may change their own role (handing over ownership); the API keeps one Owner.
  const canEdit = (member: Member) => canManage && (isOwner || ADMIN_MANAGED.has(member.role));
  const canRemove = (member: Member) => canEdit(member) && member.user_id !== userId;
  const roleOptions = isOwner ? ALL_ROLES : ALL_ROLES.filter((r) => ADMIN_MANAGED.has(r));

  const confirm = async () => {
    if (!pending) return;
    setBusy(true);
    setError("");
    try {
      if (pending.kind === "role") {
        await api.changeRole(organizationId, pending.member.user_id, pending.role);
        setMembers(
          (list) =>
            list?.map((m) =>
              m.user_id === pending.member.user_id ? { ...m, role: pending.role } : m,
            ) ?? null,
        );
      } else {
        await api.removeMember(organizationId, pending.member.user_id);
        setMembers((list) => list?.filter((m) => m.user_id !== pending.member.user_id) ?? null);
      }
    } catch (caught) {
      setError(describeMembersError(caught));
      if (caught instanceof MembersApiError && caught.status === 404) reload();
    } finally {
      setPending(null);
      setBusy(false);
    }
  };

  if (loadError) {
    return (
      <Alert
        tone="danger"
        title="We could not load the members."
        action={
          <Button size="sm" variant="outline" onClick={reload}>
            Try again
          </Button>
        }
      >
        Check your connection, then try again.
      </Alert>
    );
  }
  if (!members) return <SkeletonList rows={3} />;

  return (
    <div className="space-y-6">
      {error && (
        <Alert tone="danger" title="That change was not made.">
          {error}
        </Alert>
      )}
      {!canManage && (
        <Alert role="note">
          Only Owners and Admins can invite people, change roles or remove members.
        </Alert>
      )}

      {canManage && (
        <InviteCard
          organizationId={organizationId}
          api={api}
          isOwner={isOwner}
          origin={origin}
          onInvited={(invitation) => {
            setInvitations((list) => [
              invitation,
              ...list.filter((i) => i.email !== invitation.email),
            ]);
          }}
        />
      )}

      <Card aria-labelledby="members-title">
        <CardHeader
          id="members-title"
          title="Members"
          description={`${String(members.length)} ${members.length === 1 ? "person" : "people"} in this organization.`}
        />
        <Table containerClassName="rounded-none border-0 shadow-none">
          <THead>
            <tr>
              <Th>Member</Th>
              <Th>Role</Th>
              <Th>Joined</Th>
              {canManage && (
                <Th>
                  <span className="sr-only">Actions</span>
                </Th>
              )}
            </tr>
          </THead>
          <TBody>
            {members.map((member) => {
              const editable = canEdit(member);
              const shownRole =
                pending?.kind === "role" && pending.member.user_id === member.user_id
                  ? pending.role
                  : member.role;
              const confirming = pending !== null && pending.member.user_id === member.user_id;
              return [
                <Tr key={member.user_id}>
                  <Td>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{nameOf(member)}</span>
                      {member.user_id === userId && <Badge>You</Badge>}
                    </div>
                    {member.display_name && (
                      <p className="text-xs text-muted-foreground">{member.email}</p>
                    )}
                  </Td>
                  <Td>
                    {editable ? (
                      <select
                        className="select-field min-w-32"
                        aria-label={`Role for ${nameOf(member)}`}
                        value={shownRole}
                        disabled={busy}
                        onChange={(event) => {
                          setError("");
                          const next = event.target.value;
                          setPending(
                            next === member.role ? null : { kind: "role", member, role: next },
                          );
                        }}
                      >
                        {roleOptions.map((r) => (
                          <option key={r} value={r}>
                            {roleLabel(r)}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <Badge tone={member.role === "owner" ? "violet" : "neutral"}>
                        {roleLabel(member.role)}
                      </Badge>
                    )}
                  </Td>
                  <Td className="whitespace-nowrap text-muted-foreground">
                    {date(member.joined_at)}
                  </Td>
                  {canManage && (
                    <Td className="text-right">
                      {canRemove(member) && (
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-label={`Remove ${nameOf(member)}`}
                          title="Remove from organization"
                          className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                          disabled={busy}
                          onClick={() => {
                            setError("");
                            setPending({ kind: "remove", member });
                          }}
                        >
                          <UserMinus aria-hidden="true" />
                        </Button>
                      )}
                    </Td>
                  )}
                </Tr>,
                pending && confirming ? (
                  <tr key={`${member.user_id}-confirm`} className="border-b bg-muted/30">
                    <td colSpan={4} className="px-4 py-2">
                      <ConfirmBar
                        label={pending.kind === "role" ? "Change role?" : "Remove member?"}
                        message={
                          pending.kind === "role"
                            ? `Change ${nameOf(member)} from ${roleLabel(member.role)} to ${roleLabel(pending.role)}?`
                            : `Remove ${nameOf(member)} from the organization? They lose access at once.`
                        }
                        confirmLabel={pending.kind === "role" ? "Change role" : "Remove"}
                        destructive={pending.kind === "remove"}
                        busy={busy}
                        onConfirm={() => {
                          void confirm();
                        }}
                        onCancel={() => {
                          setPending(null);
                        }}
                      />
                    </td>
                  </tr>
                ) : null,
              ];
            })}
          </TBody>
        </Table>
      </Card>

      {canManage && (
        <PendingInvitations
          invitations={invitations}
          onRevoke={async (invitation) => {
            setError("");
            try {
              await api.revokeInvitation(organizationId, invitation.id);
              setInvitations((list) => list.filter((i) => i.id !== invitation.id));
            } catch (caught) {
              setError(describeMembersError(caught));
            }
          }}
        />
      )}
    </div>
  );
}

function ConfirmBar({
  label,
  message,
  confirmLabel,
  destructive,
  busy,
  onConfirm,
  onCancel,
}: {
  label: string;
  message: string;
  confirmLabel: string;
  destructive: boolean;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap items-center gap-2 text-sm">
      <span className="mr-auto">{message}</span>
      <Button
        size="sm"
        variant={destructive ? "destructive" : "default"}
        disabled={busy}
        onClick={onConfirm}
      >
        {confirmLabel}
      </Button>
      <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>
        Cancel
      </Button>
    </div>
  );
}

function InviteCard({
  organizationId,
  api,
  isOwner,
  origin,
  onInvited,
}: {
  organizationId: string;
  api: MembersApi;
  isOwner: boolean;
  origin: string | undefined;
  onInvited: (invitation: Invitation) => void;
}) {
  const roles: InviteRole[] = isOwner ? ["admin", "editor", "viewer"] : ["editor", "viewer"];
  const [email, setEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<InviteRole>("editor");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<CreatedInvitation | null>(null);
  const [copied, setCopied] = useState(false);

  const base = origin ?? (typeof window === "undefined" ? "" : window.location.origin);
  const link = created ? `${base}/invite?token=${encodeURIComponent(created.token)}` : "";

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    const address = email.trim();
    if (!address) return;
    setBusy(true);
    setError("");
    setCopied(false);
    try {
      const invitation = await api.invite(organizationId, address, inviteRole);
      setCreated(invitation);
      setEmail("");
      onInvited({
        id: invitation.id,
        email: invitation.email,
        role: invitation.role,
        expires_at: invitation.expires_at,
      });
    } catch (caught) {
      setError(describeMembersError(caught));
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <Card aria-labelledby="invite-title">
      <CardHeader
        id="invite-title"
        title="Invite someone"
        description="They join with the role you pick after signing in with this email address."
      />
      <CardContent className="space-y-4">
        <form
          className="flex flex-col gap-3 sm:flex-row sm:items-end"
          onSubmit={(event) => {
            void submit(event);
          }}
        >
          <div className="flex-1 space-y-1.5">
            <Label htmlFor="invite-email">Email</Label>
            <Input
              id="invite-email"
              type="email"
              autoComplete="off"
              placeholder="name@company.com"
              value={email}
              onChange={(event) => {
                setEmail(event.target.value);
              }}
              required
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="invite-role">Role</Label>
            <select
              id="invite-role"
              className="select-field"
              value={inviteRole}
              onChange={(event) => {
                setInviteRole(event.target.value as InviteRole);
              }}
            >
              {roles.map((r) => (
                <option key={r} value={r}>
                  {roleLabel(r)}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" disabled={busy || !email.trim()}>
            <MailPlus aria-hidden="true" />
            Send invite
          </Button>
        </form>
        {error && (
          <Alert tone="danger" title="The invitation was not created.">
            {error}
          </Alert>
        )}
        {created && (
          <Alert tone="success" title={`Invitation created for ${created.email}`}>
            <p className="mb-2">
              No email is sent from this environment. Copy this link and send it to them: it is
              shown only once and expires on {date(created.expires_at)}.
            </p>
            <div className="flex gap-2">
              <Input
                readOnly
                aria-label="Invite link"
                value={link}
                className="font-mono text-xs"
                onFocus={(event) => {
                  event.target.select();
                }}
              />
              <Button
                type="button"
                variant="outline"
                onClick={() => {
                  void copy();
                }}
              >
                <Copy aria-hidden="true" />
                {copied ? "Copied" : "Copy"}
              </Button>
            </div>
          </Alert>
        )}
      </CardContent>
    </Card>
  );
}

function PendingInvitations({
  invitations,
  onRevoke,
}: {
  invitations: Invitation[];
  onRevoke: (invitation: Invitation) => Promise<void>;
}) {
  return (
    <Card aria-labelledby="invitations-title">
      <CardHeader
        id="invitations-title"
        title="Pending invitations"
        description="Invitations that have not been accepted yet. Revoking one makes its link stop working."
      />
      {invitations.length === 0 ? (
        <CardContent>
          <EmptyState icon={Users} title="No pending invitations" />
        </CardContent>
      ) : (
        <Table containerClassName="rounded-none border-0 shadow-none">
          <THead>
            <tr>
              <Th>Email</Th>
              <Th>Role</Th>
              <Th>Expires</Th>
              <Th>
                <span className="sr-only">Actions</span>
              </Th>
            </tr>
          </THead>
          <TBody>
            {invitations.map((invitation) => (
              <Tr key={invitation.id}>
                <Td className="font-medium">{invitation.email}</Td>
                <Td>
                  <Badge>{roleLabel(invitation.role)}</Badge>
                </Td>
                <Td className="whitespace-nowrap text-muted-foreground">
                  {date(invitation.expires_at)}
                </Td>
                <Td className="text-right">
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={`Revoke invitation for ${invitation.email}`}
                    onClick={() => {
                      void onRevoke(invitation);
                    }}
                  >
                    <Trash2 aria-hidden="true" />
                    Revoke
                  </Button>
                </Td>
              </Tr>
            ))}
          </TBody>
        </Table>
      )}
    </Card>
  );
}
