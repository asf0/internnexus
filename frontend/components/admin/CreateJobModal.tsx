'use client';

import { useState, useEffect } from 'react';
import { Briefcase, Loader2 } from 'lucide-react';
import { Button, Input, SingleSelect, IconContainer, Alert } from '@/components/ui';
import { Modal } from '@/components/modals';
import { createJob, type CreateJobRequest } from '@/app/actions/admin';

interface CreateJobModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly onSuccess: () => void;
}

interface JobFormData {
  readonly title: string;
  readonly company: string;
  readonly location: string;
  readonly apply_url: string;
  readonly description_text: string;
  readonly job_category: string;
  readonly job_type: string;
  readonly work_mode: string;
}

const initialFormData: JobFormData = {
  title: '',
  company: '',
  location: '',
  apply_url: '',
  description_text: '',
  job_category: '',
  job_type: '',
  work_mode: '',
};

const jobTypeOptions = [
  { value: 'internship', label: 'Internship' },
  { value: 'full_time', label: 'Full Time' },
  { value: 'part_time', label: 'Part Time' },
];

const workModeOptions = [
  { value: 'remote', label: 'Remote' },
  { value: 'hybrid', label: 'Hybrid' },
  { value: 'on_site', label: 'On-site' },
];

export default function CreateJobModal({ isOpen, onClose, onSuccess }: CreateJobModalProps) {
  const [formData, setFormData] = useState<JobFormData>(initialFormData);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset form when modal closes
  useEffect(() => {
    if (!isOpen) {
      setFormData(initialFormData);
      setError(null);
    }
  }, [isOpen]);

  const updateField = (field: keyof JobFormData) => (value: string) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
  };

  const handleSubmit = async () => {
    // Validate required fields
    if (
      !formData.title.trim() ||
      !formData.company.trim() ||
      !formData.location.trim() ||
      !formData.apply_url.trim() ||
      !formData.description_text.trim()
    ) {
      setError('Please fill in all required fields');
      return;
    }

    // Validate URL format
    try {
      new URL(formData.apply_url);
    } catch {
      setError('Please enter a valid URL for the apply link');
      return;
    }

    setIsLoading(true);
    setError(null);

    const jobData: CreateJobRequest = {
      title: formData.title.trim(),
      company: formData.company.trim(),
      location: formData.location.trim(),
      apply_url: formData.apply_url.trim(),
      description_text: formData.description_text.trim(),
      job_category: formData.job_category.trim() || undefined,
      job_type: formData.job_type || undefined,
      work_mode: formData.work_mode || undefined,
    };

    try {
      const result = await createJob(jobData);

      if (result.data) {
        onClose();
        onSuccess();
      } else {
        setError(result.error || 'Failed to create job');
      }
    } catch {
      setError('Failed to create job. Please try again.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleClose = () => {
    if (!isLoading) {
      onClose();
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={handleClose}
      title={
        <div className="flex items-center gap-3">
          <IconContainer icon={Briefcase} color="blue" />
          <span>Create New Job</span>
        </div>
      }
      size="lg"
    >
      <div className="space-y-4">
        {error && <Alert type="error">{error}</Alert>}

        {/* Required Fields Section */}
        <div className="space-y-4">
          <h3 className="text-foreground text-sm font-semibold tracking-wide uppercase">
            Required Information
          </h3>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="create-job-title"
                className="text-foreground-secondary mb-1 block text-sm font-medium"
              >
                Job Title <span className="text-red-500">*</span>
              </label>
              <Input
                id="create-job-title"
                type="text"
                value={formData.title}
                onChange={(e) => updateField('title')(e.target.value)}
                placeholder="e.g. Software Engineering Intern"
                disabled={isLoading}
              />
            </div>

            <div>
              <label
                htmlFor="create-job-company"
                className="text-foreground-secondary mb-1 block text-sm font-medium"
              >
                Company <span className="text-red-500">*</span>
              </label>
              <Input
                id="create-job-company"
                type="text"
                value={formData.company}
                onChange={(e) => updateField('company')(e.target.value)}
                placeholder="e.g. Acme Corporation"
                disabled={isLoading}
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="create-job-location"
                className="text-foreground-secondary mb-1 block text-sm font-medium"
              >
                Location <span className="text-red-500">*</span>
              </label>
              <Input
                id="create-job-location"
                type="text"
                value={formData.location}
                onChange={(e) => updateField('location')(e.target.value)}
                placeholder="e.g. San Francisco, CA"
                disabled={isLoading}
              />
            </div>

            <div>
              <label
                htmlFor="create-job-apply-url"
                className="text-foreground-secondary mb-1 block text-sm font-medium"
              >
                Apply URL <span className="text-red-500">*</span>
              </label>
              <Input
                id="create-job-apply-url"
                type="url"
                value={formData.apply_url}
                onChange={(e) => updateField('apply_url')(e.target.value)}
                placeholder="https://company.com/apply"
                disabled={isLoading}
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="create-job-description"
              className="text-foreground-secondary mb-1 block text-sm font-medium"
            >
              Description <span className="text-red-500">*</span>
            </label>
            <textarea
              id="create-job-description"
              value={formData.description_text}
              onChange={(e) => updateField('description_text')(e.target.value)}
              placeholder="Enter job description..."
              disabled={isLoading}
              rows={5}
              className="border-border bg-surface text-foreground placeholder:text-foreground-muted focus:border-accent focus:ring-accent w-full resize-none rounded-lg border px-3 py-2.5 text-sm focus:ring-1 focus:outline-none disabled:cursor-not-allowed disabled:opacity-50"
            />
          </div>
        </div>

        {/* Optional Fields Section */}
        <div className="border-border space-y-4 border-t pt-4">
          <h3 className="text-foreground text-sm font-semibold tracking-wide uppercase">
            Optional Information
          </h3>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div>
              <label
                htmlFor="create-job-category"
                className="text-foreground-secondary mb-1 block text-sm font-medium"
              >
                Job Category
              </label>
              <Input
                id="create-job-category"
                type="text"
                value={formData.job_category}
                onChange={(e) => updateField('job_category')(e.target.value)}
                placeholder="e.g. Engineering"
                disabled={isLoading}
              />
            </div>

            <div>
              <p className="text-foreground-secondary mb-1 block text-sm font-medium">Job Type</p>
              <SingleSelect
                ariaLabel="Job type"
                options={jobTypeOptions}
                value={formData.job_type}
                onChange={updateField('job_type')}
                placeholder="Select type"
              />
            </div>

            <div>
              <p className="text-foreground-secondary mb-1 block text-sm font-medium">Work Mode</p>
              <SingleSelect
                ariaLabel="Work mode"
                options={workModeOptions}
                value={formData.work_mode}
                onChange={updateField('work_mode')}
                placeholder="Select mode"
              />
            </div>
          </div>
        </div>

        {/* Action Buttons */}
        <div className="border-border flex gap-3 border-t pt-4">
          <Button variant="secondary" onClick={handleClose} disabled={isLoading} className="flex-1">
            Cancel
          </Button>
          <Button variant="primary" onClick={handleSubmit} disabled={isLoading} className="flex-1">
            {isLoading ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Creating...
              </>
            ) : (
              'Create Job'
            )}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
