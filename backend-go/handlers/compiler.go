package handlers

import (
	"bytes"
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"time"

	"github.com/gofiber/fiber/v2"
)

type ExecuteRequest struct {
	Language string `json:"language"`
	Code     string `json:"code"`
}

type runResult struct {
	Stdout string `json:"stdout"`
	Stderr string `json:"stderr"`
	Output string `json:"output"`
	Code   int    `json:"code"`
	Signal string `json:"signal"`
}

type executeResponse struct {
	Run      runResult `json:"run"`
	Language string    `json:"language"`
	Version  string    `json:"version"`
}

const (
	runTimeout   = 15 * time.Second
	maxCodeBytes = 1 << 20 // 1 MiB
)

var languageMap = map[string]string{
	"js": "javascript", "ts": "typescript", "py": "python",
	"go": "go", "rs": "rust", "cpp": "c++", "c": "c", "java": "java",
	"php": "php", "rb": "ruby", "kt": "kotlin", "swift": "swift",
	"cs": "csharp", "dart": "dart", "scala": "scala", "pl": "perl",
	"lua": "lua", "r": "r", "sh": "bash",
}

// localRun describes how to execute a source file on this machine.
type localRun struct {
	ext string
	run []string
}

// supportedLanguages are the languages this host can run without a cloud
// compiler. Everything else returns a clear error instead of failing silently.
var supportedLanguages = map[string]localRun{
	"python":     {ext: ".py", run: []string{"python"}},
	"javascript": {ext: ".js", run: []string{"node"}},
	"go":         {ext: ".go", run: []string{"go", "run"}},
	"rust":       {ext: ".rs", run: []string{"rustc", "-O"}},
	"c":          {ext: ".c", run: []string{"gcc", "-O2"}},
	"c++":        {ext: ".cpp", run: []string{"g++", "-O2"}},
	"bash":       {ext: ".sh", run: []string{"bash"}},
}

// ExecuteCode runs the submitted source locally. The response mirrors the
// Piston shape the editor already understands (run.stdout / run.stderr /
// run.output), but no cloud API is involved.
func ExecuteCode(c *fiber.Ctx) error {
	var req ExecuteRequest
	if err := c.BodyParser(&req); err != nil {
		return c.Status(400).JSON(fiber.Map{"error": err.Error()})
	}
	if len(req.Code) > maxCodeBytes {
		return c.Status(413).JSON(fiber.Map{"error": "code is too large (max 1 MiB)"})
	}

	lang, ok := languageMap[req.Language]
	if !ok {
		lang = req.Language
	}
	runner, ok := supportedLanguages[lang]
	if !ok {
		return c.Status(400).JSON(fiber.Map{
			"error": fmt.Sprintf(
				"language %q is not supported by the local runner (supported: python, javascript, go, rust, c, c++, bash)",
				req.Language,
			),
		})
	}

	// Write the source to an isolated temp directory.
	dir, err := os.MkdirTemp("", "ambatucode-run-*")
	if err != nil {
		return c.Status(500).JSON(fiber.Map{"error": "could not create a temp directory"})
	}
	defer os.RemoveAll(dir)

	fileName := "main" + runner.ext
	sourcePath := filepath.Join(dir, fileName)
	if err := os.WriteFile(sourcePath, []byte(req.Code), 0o600); err != nil {
		return c.Status(500).JSON(fiber.Map{"error": "could not write the source file"})
	}

	result := runLocal(dir, sourcePath, runner)
	return c.JSON(executeResponse{
		Run:      result,
		Language: lang,
		Version:  "local",
	})
}

func runLocal(dir, sourcePath string, runner localRun) runResult {
	ctx, cancel := context.WithTimeout(context.Background(), runTimeout)
	defer cancel()

	// Debian/Ubuntu images usually only ship `python3`, while Windows and
	// many dev machines expose `python`. Resolve the interpreter once so the
	// same code runs on both.
	commandName := resolveRunCommand(runner.run[0])

	args := append([]string{}, runner.run[1:]...)
	var binaryPath string
	if runner.run[0] == "rustc" || runner.run[0] == "gcc" || runner.run[0] == "g++" {
		// Compile to a binary inside the temp dir, then execute it.
		binaryPath = filepath.Join(dir, "a.out")
		args = append(args, sourcePath, "-o", binaryPath)
	} else {
		args = append(args, sourcePath)
	}

	build := exec.CommandContext(ctx, commandName, args...)
	build.Dir = dir
	var buildOut, buildErr bytes.Buffer
	build.Stdout = &buildOut
	build.Stderr = &buildErr

	if err := build.Run(); err != nil {
		output := buildOut.String() + buildErr.String()
		if output == "" {
			output = err.Error()
		}
		return runResult{
			Stdout: buildOut.String(),
			Stderr: buildErr.String(),
			Output: output,
			Code:   exitCode(build),
		}
	}

	// Interpreted languages (python, node, go run) execute during the "build"
	// step, so its output is the final result. Only compiled languages need a
	// second command for the produced binary.
	if binaryPath == "" {
		return runResult{
			Stdout: buildOut.String(),
			Stderr: buildErr.String(),
			Output: buildOut.String() + buildErr.String(),
			Code:   exitCode(build),
		}
	}

	command := binaryPath
	var commandArgs []string

	run := exec.CommandContext(ctx, command, commandArgs...)
	run.Dir = dir
	var stdout, stderr bytes.Buffer
	run.Stdout = &stdout
	run.Stderr = &stderr
	err := run.Run()

	if ctx.Err() == context.DeadlineExceeded {
		stderr.WriteString("\nExecution timed out after 15 seconds.\n")
	}
	if err != nil && stderr.Len() == 0 {
		stderr.WriteString(err.Error())
	}

	return runResult{
		Stdout: stdout.String(),
		Stderr: stderr.String(),
		Output: stdout.String() + stderr.String(),
		Code:   exitCode(run),
	}
}

func exitCode(cmd *exec.Cmd) int {
	if cmd.ProcessState == nil {
		return -1
	}
	return cmd.ProcessState.ExitCode()
}

// resolveRunCommand returns the first available executable for a language
// runner. It only special-cases Python, where Linux distributions commonly
// provide `python3` instead of `python`.
func resolveRunCommand(name string) string {
	if _, err := exec.LookPath(name); err == nil {
		return name
	}
	if name == "python" {
		if _, err := exec.LookPath("python3"); err == nil {
			return "python3"
		}
	}
	return name
}
