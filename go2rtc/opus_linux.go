package miss

/*
#cgo pkg-config: opus
#include <opus.h>
*/
import "C"
import (
	"fmt"
	"unsafe"
)

type opusEncoder struct{ state *C.OpusEncoder }

func newOpusEncoder(_ string) (*opusEncoder, error) {
	var status C.int
	state := C.opus_encoder_create(16000, 1, C.OPUS_APPLICATION_VOIP, &status)
	if state == nil {
		return nil, fmt.Errorf("Opus initialization: %d", status)
	}
	return &opusEncoder{state}, nil
}

func (e *opusEncoder) encode(pcm []byte) []byte {
	if len(pcm) == 0 || len(pcm)%2 != 0 {
		return nil
	}
	data := make([]byte, 1275)
	n := C.opus_encode(e.state, (*C.opus_int16)(unsafe.Pointer(&pcm[0])), C.int(len(pcm)/2),
		(*C.uchar)(unsafe.Pointer(&data[0])), C.opus_int32(len(data)))
	if n < 0 {
		return nil
	}
	return data[:n]
}

func (e *opusEncoder) close() { C.opus_encoder_destroy(e.state) }
