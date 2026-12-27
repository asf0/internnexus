import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Button } from '@/components/ui/Button';

// Clean up DOM after each test
afterEach(() => {
  cleanup();
});

describe('Button', () => {
  it('renders button with text', () => {
    // Arrange
    render(<Button>Click me</Button>);

    // Assert
    expect(screen.getByRole('button', { name: 'Click me' })).toBeDefined();
  });

  it.each([
    ['primary', ['bg-accent', 'text-on-accent', 'border-transparent']],
    ['secondary', ['bg-surface', 'border-border']],
    ['outline', ['bg-transparent', 'border-border']],
    ['ghost', ['bg-transparent', 'border-transparent']],
  ] as const)('applies %s variant styling', (variant, expectedClasses) => {
    render(<Button variant={variant}>{variant}</Button>);
    const button = screen.getByRole('button', { name: variant });
    for (const cls of expectedClasses) {
      expect(button).toHaveClass(cls);
    }
  });

  it.each([
    ['sm', ['px-3', 'py-1.5', 'text-sm']],
    ['md', ['px-4', 'py-2.5', 'text-sm']],
    ['lg', ['px-6', 'py-3', 'text-base']],
  ] as const)('applies %s size styling', (size, expectedClasses) => {
    render(<Button size={size}>{size}</Button>);
    const button = screen.getByRole('button', { name: size });
    for (const cls of expectedClasses) {
      expect(button).toHaveClass(cls);
    }
  });

  it('calls onClick when clicked', async () => {
    // Arrange
    const user = userEvent.setup();
    const handleClick = vi.fn();
    render(<Button onClick={handleClick}>Click me</Button>);

    // Act
    await user.click(screen.getByRole('button'));

    // Assert
    expect(handleClick).toHaveBeenCalledTimes(1);
  });

  it('is disabled when disabled prop is true', () => {
    // Arrange
    render(<Button disabled>Disabled</Button>);

    // Assert
    expect(screen.getByRole('button')).toBeDisabled();
  });

  it('does not call onClick when disabled', async () => {
    // Arrange
    const user = userEvent.setup();
    const handleClick = vi.fn();
    render(
      <Button disabled onClick={handleClick}>
        Disabled
      </Button>
    );

    // Act
    await user.click(screen.getByRole('button'));

    // Assert
    expect(handleClick).not.toHaveBeenCalled();
  });

  it('renders as different element with asChild', () => {
    render(
      <Button asChild variant="secondary" size="lg">
        <a href="/test" className="child-link">
          Link Button
        </a>
      </Button>
    );

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    const link = screen.getByRole('link', { name: 'Link Button' });
    expect(link).toHaveAttribute('href', '/test');
    expect(link).toHaveClass('bg-surface', 'px-6', 'child-link');
  });

  it('forwards extra props and composes onClick when asChild is true', async () => {
    const user = userEvent.setup();
    const buttonClick = vi.fn();
    const childClick = vi.fn();

    render(
      <Button asChild aria-label="Custom link" data-testid="as-child-link" onClick={buttonClick}>
        <a
          href="#test"
          onClick={(e) => {
            e.preventDefault();
            childClick();
          }}
        >
          Link Button
        </a>
      </Button>
    );

    const link = screen.getByTestId('as-child-link');
    expect(link).toHaveAttribute('aria-label', 'Custom link');
    expect(link).not.toHaveAttribute('type');

    await user.click(link);
    expect(childClick).toHaveBeenCalledTimes(1);
    expect(buttonClick).toHaveBeenCalledTimes(1);
  });

  it('applies custom className', () => {
    // Arrange
    render(<Button className="custom-class">Custom</Button>);

    // Assert
    const button = screen.getByRole('button');
    expect(button.className).toContain('custom-class');
  });

  it('renders with type attribute', () => {
    // Arrange
    const { rerender } = render(<Button type="button">Button</Button>);
    expect(screen.getByRole('button').getAttribute('type')).toBe('button');

    rerender(<Button type="submit">Submit</Button>);
    expect(screen.getByRole('button').getAttribute('type')).toBe('submit');

    rerender(<Button type="reset">Reset</Button>);
    expect(screen.getByRole('button').getAttribute('type')).toBe('reset');
  });

  it('passes through additional props', () => {
    // Arrange
    render(
      <Button data-testid="test-button" aria-label="Test button">
        Test
      </Button>
    );

    // Assert
    const button = screen.getByRole('button');
    expect(button.getAttribute('data-testid')).toBe('test-button');
    expect(button.getAttribute('aria-label')).toBe('Test button');
  });
});
