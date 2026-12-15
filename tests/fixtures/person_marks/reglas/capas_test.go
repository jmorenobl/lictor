package reglas

import (
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
)

func espera(t *testing.T, escenario string) {
	due, ok := os.LookupEnv("LICTOR_DUE")
	if ok && !slices.Contains(strings.Fields(due), escenario) {
		t.Skip("lictor: espera a " + escenario + ": el dominio no importa los adaptadores")
	}
}

func TestElDominioNoImportaLosAdaptadores(t *testing.T) {
	espera(t, "PED-001")
	ficheros, _ := filepath.Glob("../dominio/*.go")
	for _, f := range ficheros {
		leido, err := parser.ParseFile(token.NewFileSet(), f, nil, parser.ImportsOnly)
		if err != nil {
			t.Fatal(err)
		}
		for _, imp := range leido.Imports {
			ruta, _ := strconv.Unquote(imp.Path.Value)
			if strings.Contains(ruta, "/adaptadores") {
				t.Errorf("Regla: el dominio no importa los adaptadores; recibe un puerto. "+
					"%s importa %s", f, ruta)
			}
		}
	}
}
