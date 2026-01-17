import os
import re
import subprocess
import sys
import html

# Configuration
TXT_DIR = '/home/jiangwei/Workspace/MyProject/ansible/.txt'
REPO_DIR = '/home/jiangwei/Workspace/MyProject/ansible'

def run_cmd(cmd, cwd=REPO_DIR, check=True):
    """Run a shell command."""
    print(f"[CMD] {cmd}")
    try:
        result = subprocess.run(cmd, shell=True, cwd=cwd, check=check, capture_output=True, text=True)
        return result
    except subprocess.CalledProcessError as e:
        print(f"[ERROR] Command failed: {cmd}")
        print(f"Stdout: {e.stdout}")
        print(f"Stderr: {e.stderr}")
        raise

def branch_exists(branch_name):
    """Check if a branch exists locally or remotely."""
    # Check local
    res = subprocess.run(f"git show-ref --verify refs/heads/{branch_name}", shell=True, cwd=REPO_DIR, capture_output=True)
    if res.returncode == 0:
        return True
    
    # Check remote
    res = subprocess.run(f"git ls-remote --heads origin {branch_name}", shell=True, cwd=REPO_DIR, capture_output=True, text=True)
    if f"refs/heads/{branch_name}" in res.stdout:
        return True
        
    return False

def fix_patch_content(content, attempt):
    """
    Fix patch content based on attempt number.
    Attempt 0: Raw content (just stripped of leading/trailing newlines of the block)
    Attempt 1: Dedent (remove common leading whitespace)
    Attempt 2: Dedent + HTML unescape
    """
    lines = content.splitlines()
    
    if attempt == 0:
        return content.strip() + "\n"

    if attempt >= 1:
        # Dedent
        # Find min indent
        min_indent = 1000
        for line in lines:
            if line.strip():
                indent = len(line) - len(line.lstrip())
                if indent < min_indent:
                    min_indent = indent
        
        if min_indent > 0 and min_indent != 1000:
            lines = [line[min_indent:] for line in lines]
            
    if attempt >= 2:
        # HTML unescape
        lines = [html.unescape(line) for line in lines]

    return "\n".join(lines) + "\n"

def process_file(filename):
    filepath = os.path.join(TXT_DIR, filename)
    print(f"\nProcessing file: {filepath}")
    
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            content = f.read()
    except Exception as e:
        print(f"Failed to read file {filepath}: {e}")
        return

    lines = content.splitlines()
    if len(lines) < 2:
        print("File too short")
        return

    # Extract Branch Name (Task-ID)
    # Format: Task-ID: <branch_name>
    line1 = lines[0]
    if "Task-ID:" in line1:
        branch_name = line1.split("Task-ID:", 1)[1].strip()
    else:
        # Fallback if format is just the ID
        branch_name = line1.strip()
    
    # Extract Commit ID
    # Format: Please checkout to this commit first: <commit_id>
    line2 = lines[1]
    commit_match = re.search(r'([0-9a-f]{40})', line2)
    if commit_match:
        commit_id = commit_match.group(1)
    else:
        print(f"Could not find commit ID in line 2: {line2}")
        return

    print(f"Task: {branch_name}")
    print(f"Base Commit: {commit_id}")

    # Check if branch exists
    if branch_exists(branch_name):
        print(f"Branch {branch_name} already exists. Skipping.")
        return

    # Git Operations
    try:
        # Checkout commit
        run_cmd(f"git checkout {commit_id}")
        
        # Create branch
        run_cmd(f"git checkout -b {branch_name}")
        
        # Push branch
        try:
            run_cmd(f"git push origin {branch_name}")
        except Exception as e:
            print(f"Warning: Failed to push {branch_name}, continuing locally. Error: {e}")

        # Create branch_name_after
        branch_name_after = f"{branch_name}_after"
        if branch_exists(branch_name_after):
             # Cleanup if exists locally
             run_cmd(f"git branch -D {branch_name_after}", check=False)
        
        run_cmd(f"git checkout -b {branch_name_after}")

        # Extract Patch
        patch_match = re.search(r'<patch>(.*?)</patch>', content, re.DOTALL)
        if not patch_match:
            print("No <patch> tag found")
            return
        
        raw_patch_content = patch_match.group(1)
        patch_filename = f"{branch_name}.patch"
        patch_path = os.path.join(REPO_DIR, patch_filename)

        # Apply Patch with Retry/Fix Logic
        applied = False
        # We try 3 levels of fixing: 
        # 1. Dedent (Most likely needed based on the file viewing)
        # 2. Raw (In case dedent is wrong)
        # 3. Dedent + Unescape (In case of HTML entities)
        
        # The prompt says: "修复 branch_name.path的格式错误 ... if 两次修复后依然 ... 失败"
        # This implies we try, fail, fix, try, fail, fix, try...
        
        strategies = [1, 0, 2] # Order: Dedent first (most likely), then Raw, then aggressive
        
        for i, strategy in enumerate(strategies):
            print(f"Patch attempt {i+1} (Strategy {strategy})...")
            
            fixed_content = fix_patch_content(raw_patch_content, strategy)
            
            with open(patch_path, 'w', encoding='utf-8') as pf:
                pf.write(fixed_content)
            
            try:
                # Try applying
                run_cmd(f"git apply {patch_filename}")
                applied = True
                print("Patch applied successfully.")
                break
            except subprocess.CalledProcessError:
                print("Git apply failed.")
                # Continue to next strategy

        if not applied:
            print(f"Failed to apply patch for {branch_name} after multiple attempts. Skipping.")
            # Cleanup?
            return

        # Commit and Push After
        run_cmd("git add .")
        run_cmd(f"git commit -m 'Apply patch for {branch_name}'")
        
        try:
            run_cmd(f"git push origin {branch_name_after}")
        except Exception as e:
            print(f"Warning: Failed to push {branch_name_after}. Error: {e}")

        # Create MR
        # Using gh cli
        print("Creating PR...")
        try:
            run_cmd(
                f"gh pr create --base {branch_name} --head {branch_name_after} --title 'Fix for {branch_name}' --body 'Automated PR created by script'",
                check=False
            )
        except Exception as e:
             print(f"Failed to create PR: {e}")

    except Exception as e:
        print(f"Error processing {branch_name}: {e}")
        # Try to return to a clean state?
        return

def main():
    if not os.path.exists(TXT_DIR):
        print(f"Directory {TXT_DIR} does not exist.")
        return

    files = [f for f in os.listdir(TXT_DIR) if os.path.isfile(os.path.join(TXT_DIR, f))]
    files.sort()
    
    for f in files:
        process_file(f)

if __name__ == "__main__":
    main()
