@echo off
setlocal EnableExtensions

set "REMOTE_NAME=damapql-lib"
set "SUBTREE_PREFIX=app/damapql"
set "REMOTE_BRANCH=main_v1"
set "STASHED=0"
set "ACTION="

echo ========================================
echo DAMapQL Subtree Tool
echo ========================================
echo.

REM --------------------------------------------------
REM Ask: pull or push
REM --------------------------------------------------

:ask_action
set "ACTION="
set /p "ACTION=Operation [pull/push]: "
if /i "%ACTION%"=="pull" goto action_ok
if /i "%ACTION%"=="push" goto action_ok
echo Please type "pull" or "push".
echo.
goto ask_action

:action_ok
if /i "%ACTION%"=="pull" set "ACTION=pull"
if /i "%ACTION%"=="push" set "ACTION=push"

REM --------------------------------------------------
REM Ask: branch name (default main)
REM --------------------------------------------------

set "REMOTE_BRANCH=main_v1"
set /p "REMOTE_BRANCH=Branch name [main_v1]: "
if "%REMOTE_BRANCH%"=="" set "REMOTE_BRANCH=main_v1"

echo.
echo Operation:  %ACTION%
echo Branch:     %REMOTE_BRANCH%
echo.

REM --------------------------------------------------
REM Locate and enter the Git repository root
REM --------------------------------------------------

for /f "delims=" %%I in ('git rev-parse --show-toplevel 2^>nul') do (
    set "REPO_ROOT=%%I"
)

if not defined REPO_ROOT (
    echo ERROR: This script is not running inside a Git repository.
    goto failed
)

pushd "%REPO_ROOT%"

echo Repository: %REPO_ROOT%
echo Subtree:    %SUBTREE_PREFIX%
echo Remote:     %REMOTE_NAME%/%REMOTE_BRANCH%
echo.

REM --------------------------------------------------
REM Validate subtree directory
REM --------------------------------------------------

if not exist "%SUBTREE_PREFIX%" (
    echo ERROR: Subtree directory does not exist:
    echo        %REPO_ROOT%\%SUBTREE_PREFIX%
    goto failed_with_popd
)

REM --------------------------------------------------
REM Validate remote
REM --------------------------------------------------

git remote get-url "%REMOTE_NAME%" >nul 2>&1

if errorlevel 1 (
    echo ERROR: Git remote "%REMOTE_NAME%" is not configured.
    echo.
    echo Configure it using:
    echo git remote add %REMOTE_NAME% https://github.com/atherashraf/damapql-lib.git
    echo git fetch %REMOTE_NAME%
    echo.
    goto failed_with_popd
)

REM --------------------------------------------------
REM Dispatch to the requested operation
REM --------------------------------------------------

if /i "%ACTION%"=="pull" goto do_pull
if /i "%ACTION%"=="push" goto do_push

goto failed_with_popd


REM ==================================================
REM PULL
REM ==================================================

:do_pull

REM --------------------------------------------------
REM Detect tracked, staged, modified and untracked files
REM --------------------------------------------------

git status --porcelain | findstr . >nul

if not errorlevel 1 (
    echo Local changes detected.
    echo Creating a temporary stash...
    echo.

    git stash push -u -m "auto-stash before DAMapQL subtree pull"

    if errorlevel 1 (
        echo.
        echo ERROR: Could not stash the local changes.
        goto failed_with_popd
    )

    set "STASHED=1"
) else (
    echo Working tree is clean.
)

REM --------------------------------------------------
REM Pull the subtree
REM --------------------------------------------------

echo.
echo Pulling DAMapQL subtree from %REMOTE_NAME%/%REMOTE_BRANCH%...
echo.

git subtree pull ^
    --prefix="%SUBTREE_PREFIX%" ^
    "%REMOTE_NAME%" ^
    "%REMOTE_BRANCH%" ^
    --squash

if errorlevel 1 (
    echo.
    echo ERROR: DAMapQL subtree pull failed.

    if "%STASHED%"=="1" (
        echo.
        echo Your local changes remain safely stored in the Git stash.
        echo Resolve or abort the failed subtree operation first.
        echo Then restore your changes with:
        echo.
        echo     git stash pop
    )

    goto failed_with_popd
)

REM --------------------------------------------------
REM Restore temporarily stashed changes
REM --------------------------------------------------

if "%STASHED%"=="1" (
    echo.
    echo Restoring local changes...
    echo.

    git stash pop

    if errorlevel 1 (
        echo.
        echo WARNING: The subtree pull succeeded, but restoring the
        echo stashed changes produced conflicts.
        echo.
        echo Resolve the conflicts and commit the result.
        goto failed_with_popd
    )
)

echo.
echo ========================================
echo DAMapQL subtree pull completed
echo successfully.
echo ========================================

popd
pause
exit /b 0


REM ==================================================
REM PUSH
REM ==================================================

:do_push

REM --------------------------------------------------
REM Check for uncommitted subtree changes
REM --------------------------------------------------

git status --porcelain -- "%SUBTREE_PREFIX%" | findstr . >nul

if not errorlevel 1 (
    echo ERROR: The DAMapQL subtree contains uncommitted changes.
    echo.
    echo A subtree push only includes committed changes.
    echo Review and commit them first:
    echo.
    echo     git status -- "%SUBTREE_PREFIX%"
    echo     git add "%SUBTREE_PREFIX%"
    echo     git commit -m "Update DAMapQL"
    echo.
    goto failed_with_popd
)

echo DAMapQL subtree has no uncommitted changes.

REM --------------------------------------------------
REM Show the commit being used
REM --------------------------------------------------

echo.
echo Current host repository commit:
git log -1 --oneline

if errorlevel 1 (
    echo.
    echo ERROR: Unable to read the current Git commit.
    goto failed_with_popd
)

REM --------------------------------------------------
REM Push subtree history to the standalone repository
REM --------------------------------------------------

echo.
echo Pushing DAMapQL subtree to %REMOTE_NAME%/%REMOTE_BRANCH%...
echo.

git subtree push ^
    --prefix="%SUBTREE_PREFIX%" ^
    "%REMOTE_NAME%" ^
    "%REMOTE_BRANCH%"

if errorlevel 1 (
    echo.
    echo ERROR: DAMapQL subtree push failed.
    echo.
    echo Possible reasons:
    echo   - The remote contains newer commits.
    echo   - Authentication failed.
    echo   - The remote URL is incorrect.
    echo   - The remote branch rejected the update.
    echo.
    echo If the remote contains newer changes, run the subtree
    echo pull first, resolve any conflicts, commit, and then
    echo run this push again.
    goto failed_with_popd
)

echo.
echo ========================================
echo DAMapQL subtree push completed
echo successfully.
echo ========================================

popd
pause
exit /b 0


:failed_with_popd
popd

:failed
echo.
echo Operation did not complete successfully.
pause
exit /b 1