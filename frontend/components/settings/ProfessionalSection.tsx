'use client';

import { useRef } from 'react';
import { Plus, X } from 'lucide-react';
import { Card, CardContent, FormField, Input, Badge, Button } from '@/components/ui';

interface TagListFieldProps {
  readonly id: string;
  readonly label: string;
  readonly placeholder: string;
  readonly items: ReadonlyArray<string>;
  readonly onAdd: (value: string) => void;
  readonly onRemove: (value: string) => void;
}

function TagListField({ id, label, placeholder, items, onAdd, onRemove }: TagListFieldProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  const submitInput = (input: HTMLInputElement | null) => {
    if (!input?.value) return;
    onAdd(input.value);
    input.value = '';
    input.focus();
  };

  return (
    <div className="mt-6">
      <label htmlFor={id} className="text-foreground-secondary mb-2 block text-sm font-medium">
        {label}
      </label>
      <div className="mb-2 flex flex-wrap gap-2">
        {items.map((item) => (
          <Badge key={item} variant="outline">
            {item}
            <button
              type="button"
              aria-label={`Remove ${item}`}
              onClick={() => onRemove(item)}
              className="hover:text-foreground focus-visible:ring-focus-ring ml-1 rounded-full focus-visible:ring-2 focus-visible:outline-none"
            >
              <X className="h-3 w-3" />
            </button>
          </Badge>
        ))}
      </div>
      <div className="flex gap-2">
        <Input
          ref={inputRef}
          id={id}
          type="text"
          placeholder={placeholder}
          className="flex-1"
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              submitInput(e.currentTarget);
            }
          }}
        />
        <Button variant="secondary" size="sm" onClick={() => submitInput(inputRef.current)}>
          <Plus className="h-5 w-5" />
          Add
        </Button>
      </div>
    </div>
  );
}

interface ProfessionalSectionProps {
  readonly jobTitle: string;
  readonly company: string;
  readonly industry: string;
  readonly linkedinUrl: string;
  readonly portfolioUrl: string;
  readonly skills: ReadonlyArray<string>;
  readonly preferredLocations: ReadonlyArray<string>;
  readonly onFieldChange: (field: string, value: string) => void;
  readonly onAddSkill: (skill: string) => void;
  onRemoveSkill: (skill: string) => void;
  onAddLocation: (location: string) => void;
  onRemoveLocation: (location: string) => void;
}

export function ProfessionalSection({
  jobTitle,
  company,
  industry,
  linkedinUrl,
  portfolioUrl,
  skills,
  preferredLocations,
  onFieldChange,
  onAddSkill,
  onRemoveSkill,
  onAddLocation,
  onRemoveLocation,
}: Readonly<ProfessionalSectionProps>) {
  return (
    <Card>
      <CardContent>
        <div className="mb-6">
          <h2 className="text-foreground text-xl font-semibold">Professional Information</h2>
          <p className="text-foreground-muted mt-1 text-sm">
            Information used to personalize your job search
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <FormField
            label="Job Title"
            value={jobTitle}
            onChange={(value) => onFieldChange('job_title', value)}
            placeholder="Software Engineer"
          />

          <FormField
            label="Company"
            value={company}
            onChange={(value) => onFieldChange('company', value)}
            placeholder="Acme Inc."
          />

          <FormField
            label="Industry"
            value={industry}
            onChange={(value) => onFieldChange('industry', value)}
            placeholder="Technology"
          />

          <FormField
            label="LinkedIn URL"
            value={linkedinUrl}
            onChange={(value) => onFieldChange('linkedin_url', value)}
            placeholder="https://linkedin.com/in/username"
          />

          <div className="md:col-span-2">
            <FormField
              label="Portfolio / Website"
              value={portfolioUrl}
              onChange={(value) => onFieldChange('portfolio_url', value)}
              placeholder="https://yourportfolio.com"
            />
          </div>
        </div>

        <TagListField
          id="profile-skill"
          label="Skills"
          placeholder="Add a skill (e.g., Python, React)"
          items={skills}
          onAdd={onAddSkill}
          onRemove={onRemoveSkill}
        />

        <TagListField
          id="profile-preferred-location"
          label="Preferred Job Locations"
          placeholder="Add a location (e.g., San Francisco, Remote)"
          items={preferredLocations}
          onAdd={onAddLocation}
          onRemove={onRemoveLocation}
        />
      </CardContent>
    </Card>
  );
}
